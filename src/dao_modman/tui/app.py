"""Main screen and key bindings."""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

import httpx2
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.timer import Timer
from textual.widgets import DataTable, Footer, Header, Input, Label, ProgressBar, Static

from ..core import (
    addins,
    adopt,
    console,
    daolib,
    deploy,
    ipc,
    itemlists,
    laa,
    launch,
    moditems,
    pathops,
    paths,
    report,
    terminal,
    textures,
    updates,
)
from ..core.config import (
    TOKEN_VAR,
    Config,
    ConfigError,
    load_config,
    save_token,
    set_option,
)
from ..core.dazip import AddIn
from ..core.install import install_from_nexus, link_to_nexus
from ..core.library import Library, LibraryError
from ..core.metadata import MetadataError
from ..core.models import Mod, PathOp, ProfileEntry
from ..core.nexus import (
    GAME,
    NexusClient,
    NexusError,
    NxmLink,
    default_files,
    download_page,
    newest_file_id,
    parse_nxm,
)
from .screens import (
    FILTER_DELAY,
    ChoiceScreen,
    ConfirmScreen,
    ConflictsScreen,
    GroupScreen,
    ItemsScreen,
    KeysScreen,
    NexusAddScreen,
    OptionsScreen,
    PathOpsScreen,
    ProgressScreen,
    TextPromptScreen,
    TextScreen,
    UnapplyScreen,
)
from .settings import SettingsScreen, SetupWizard

ENABLED = "✓"
ENDORSED = "♥"  # the text heart: one cell wide everywhere, unlike the emoji
T = TypeVar("T")

COLUMNS = ("#", "On", "Name", "Version", "Group", "Kind", "Source", ENDORSED, "Ignored", "Notes")


@dataclass
class _Startup:
    """What the startup checks found."""

    plan: deploy.Plan | None = None
    states: dict[str, str] = field(default_factory=dict)  # mod id -> applied state
    foreign: list[tuple[str, Path]] = field(default_factory=list)
    adoptable: int = 0
    rolled_back: bool = False
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Row:
    """One row of the mod list, kept so that filtering does not rebuild it."""

    mod_id: str | None  # None: an official DLC
    key: str
    cells: list[Text]
    texts: tuple[str, ...]  # what the filter looks in


class DownloadRow(Horizontal):
    """One running download: name and progress."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.label = name

    def compose(self) -> ComposeResult:
        yield Label(self.label, markup=False)
        yield ProgressBar()

    def set_title(self, name: str) -> None:
        self.label = name
        self.query_one(Label).update(name)

    def set_progress(self, done: int, total: int | None) -> None:
        self.query_one(ProgressBar).update(total=total, progress=done)


@dataclass(frozen=True)
class Key:
    """One command of the main screen: its binding, and how it is presented."""

    keys: str  # as for textual's Binding; the first key is the one shown
    action: str
    label: str  # short, for the footer
    help: str  # one line, for the key overview
    section: str
    footer: bool = False  # the footer only has room for the everyday keys
    display: str | None = None  # how to show the key, if not by its name
    footer_display: str | None = None  # in the footer, when one entry stands for two keys


# Both the footer and the key overview (`?`) are built from this table. Footer entries
# appear in this order; together they must fit an 80 column terminal.
KEYS = [
    Key("space", "toggle", "On/off", "Switch the mod on or off", "Mod list", footer=True),
    Key(
        "K,ctrl+up",
        "move(-1)",
        "Move",
        "Move the mod up (lower priority)",
        "Mod list",
        footer=True,
        footer_display="K/J",  # one footer entry for both directions
    ),
    Key("J,ctrl+down", "move(1)", "Down", "Move the mod down (higher priority)", "Mod list"),
    Key("n", "add_nexus", "Nexus", "Add a mod from Nexus (URL, id or nxm:// link)", "Nexus", True),
    Key("a", "apply", "Apply", "Apply the enabled mods to the game", "Game", footer=True),
    Key("x", "unapply", "Unapply", "Remove the applied mods from the game", "Game", footer=True),
    Key("l", "launch", "Launch", "Launch the game", "Game", footer=True),
    Key("question_mark", "keys", "Keys", "Show this overview", "App", footer=True, display="?"),
    Key("q", "quit", "Quit", "Quit", "App", footer=True),
    Key(
        "s",
        "settings",
        "Settings",
        "Settings: game folders, Nexus API key, nxm:// links, setup wizard",
        "App",
    ),
    Key("r", "rename", "Rename", "Rename the mod", "Mod list"),
    Key("g", "group", "Group", "Assign the mod to a group", "Mod list"),
    Key("delete", "remove", "Remove", "Remove the mod from the library", "Mod list"),
    Key("i", "import_file", "Import", "Import a local archive", "Mod list"),
    Key(
        "U", "update_from_file", "From file", "Update a local mod from a newer archive", "Mod list"
    ),
    Key("h", "toggle_official", "DLC", "Hide or show the game's official DLC", "Mod list"),
    Key("slash", "filter", "Filter", "Filter the list by name or group", "Mod list", display="/"),
    Key("escape", "clear_filter", "Unfilter", "Clear the filter", "Mod list", display="esc"),
    Key("e", "edit_paths", "Files", "Choose which of a mod's files are installed", "Mod contents"),
    Key("p", "options", "Options", "Choose the variants of an override package", "Mod contents"),
    Key("v", "conflicts", "Conflicts", "Show the files the mod shares with others", "Mod contents"),
    Key("L", "items", "Items", "List the items a mod adds, by their in-game names", "Mod contents"),
    Key("o", "open_page", "Nexus page", "Open the mod's Nexus page in the browser", "Nexus"),
    Key("c", "check_updates", "Check", "Check Nexus for updates", "Nexus"),
    Key("u", "update", "Update", "Update the mod to its newest file", "Nexus"),
    Key("E", "endorse", "Endorse", "Endorse the mod on Nexus, or take that back", "Nexus"),
    Key(
        "t",
        "tools",
        "Tools",
        "Tools: LAA patch, texture size, conflicts, DAOLib, console, creator report",
        "Game",
    ),
]
SECTIONS = ("Mod list", "Mod contents", "Nexus", "Game", "App")


def token_hint() -> str:
    """How to give dao-modman the Nexus API token."""
    return f"enter it in the settings (s), or set {TOKEN_VAR}"


def key_overview() -> list[tuple[str, list[tuple[str, str]]]]:
    """The commands by section, as `(key as shown, description)` pairs."""
    return [
        (
            section,
            [
                (key.display or key.keys.partition(",")[0], key.help)
                for key in KEYS
                if key.section == section
            ],
        )
        for section in SECTIONS
    ]


class ModManApp(App[None]):
    TITLE = "dao-modman"
    CSS_PATH = "app.tcss"
    BINDINGS = [
        Binding(
            key.keys,
            key.action,
            key.label,
            show=key.footer,
            key_display=key.footer_display or key.display,
        )
        for key in KEYS
    ]

    def __init__(
        self,
        config: Config,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        links: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self._transport = transport  # for a Nexus client made later, with a new API key
        self.library = Library(  # loaded by startup
            config.dirs, config.ignore, load=False, unrar_command=config.unrar_command
        )
        self.game_data = moditems.GameData()  # read on demand, kept for the session
        self.nexus = (
            NexusClient(config.nexus_token, transport=transport) if config.nexus_token else None
        )
        self.account: dict | None = None
        self.updates: set[str] = set()
        self.foreign: list[tuple[str, Path]] = []  # files in the mod dirs we do not manage
        self._pending = 0  # mods whose files differ from the last apply
        self.filter_text = ""  # only rows whose name or group contains it are shown
        self._row_ids: list[str | None] = []  # the mod of each table row; None: official DLC
        self._rows: list[_Row] = []  # every row of the last refresh, the filter picks from them
        self._filter_timer: Timer | None = None  # applies the typed filter once typing pauses
        self._busy = False  # a long operation is running behind a progress dialog
        self._addins_error_shown = False
        self._links = links or []  # nxm:// links to download right after start
        # (mod id, file id) already in the library, to be added again when its link arrives
        self._again: set[tuple[int, int]] = set()
        self._lock: ipc.InstanceLock | None = None
        self._server: asyncio.Server | None = None
        self.started = asyncio.Event()  # set once the startup checks are done

    # -- layout -----------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="filter by name or group", id="filter")
        yield DataTable(id="mods", cursor_type="row", zebra_stripes=True)
        yield Vertical(id="downloads")
        yield Static("", id="status", markup=False)
        yield Footer(show_command_palette=False)

    async def on_mount(self) -> None:
        self.query_one("#mods", DataTable).add_columns(*COLUMNS)
        self.query_one("#downloads").display = False
        self.query_one("#filter").display = False
        self.query_one("#mods").focus()
        self._busy = True  # no keys until the library is loaded
        self.startup()

    @work(exclusive=True, group="startup")
    async def startup(self) -> None:
        """Load and check everything behind a progress dialog, then fill the mod list."""
        result = await self.run_with_progress(
            "Starting dao-modman", self._startup_checks, splash=True
        )
        self.foreign = result.foreign
        self.refresh_table(plan=result.plan, states=result.states)
        for error in [*self.library.errors, *result.errors]:
            self.notify(error, severity="error", timeout=15, markup=False)
        if result.rolled_back:
            self.notify(
                "The last apply did not finish and has been rolled back: nothing is applied",
                severity="warning",
                timeout=15,
            )
        if self.config.token_warning:
            self.notify(self.config.token_warning, severity="warning", timeout=15, markup=False)
        if result.adoptable:
            self.notify(
                f"{result.adoptable} file(s) in the mod directories are not managed by"
                " dao-modman: t \u2192 Adopt takes them over",
                timeout=10,
                markup=False,
            )
        self.started.set()
        self.check_for_update()
        if self.nexus:
            self.load_account()
        await self.listen()
        if (step := self._setup_step()) is not None:
            await self.push_screen_wait(SetupWizard(step))
        for url in self._links:
            if error := self.receive_link(url):
                self.error(error)

    def _setup_step(self) -> str | None:
        """Where the setup wizard starts by itself: first start, or the game is not found."""
        file = self.config.config_file
        if file is None:
            return None
        if not file.exists():
            return "welcome"
        if not (self.config.game_user_dir and self.config.game_install_dir):
            return "game"
        return None

    def action_settings(self) -> None:
        self.push_screen(SettingsScreen())

    def config_changed(self) -> None:
        """Take over config.toml after the settings changed it; most settings apply at once."""
        old = self.config
        try:
            fresh = load_config(old.config_file)
        except ConfigError as exc:
            self.error(exc)
            return
        fresh.runtime_dir = old.runtime_dir  # the running instance keeps listening there
        fresh.nexus_token, fresh.token_warning = old.nexus_token, old.token_warning
        if fresh.dirs != old.dirs:
            self.notify("The new library or downloads folder is used after a restart")
            fresh.dirs = old.dirs
        self.config = fresh
        self.library.unrar_command = fresh.unrar_command
        if fresh.ignore != old.ignore:
            self.library.set_ignore(fresh.ignore)
        if (fresh.game_user_dir, fresh.game_install_dir) != (
            old.game_user_dir,
            old.game_install_dir,
        ):
            self.refresh_foreign()
        self.refresh_table()

    @work(exclusive=True, group="token")
    async def use_token(self, token: str, done: Callable[[], None] | None = None) -> None:
        """Check a new Nexus API key, then save it and use it from now on."""
        client = NexusClient(token, transport=self._transport)
        try:
            account = await client.validate()
        except NexusError as exc:
            await client.aclose()
            self.error(f"Nexus did not accept the key: {exc}")
            return
        directory = (
            self.config.config_file.parent if self.config.config_file else paths.config_dir()
        )
        try:
            save_token(directory, token)
        except OSError as exc:
            await client.aclose()
            self.error(exc)
            return
        if self.nexus:
            await self.nexus.aclose()
        self.nexus, self.account = client, account
        self.config.nexus_token, self.config.token_warning = token, None
        self.refresh_status()
        self.load_endorsements()
        kind = "premium" if account.get("is_premium") else "free"
        self.notify(
            f"Nexus API key saved: account {account.get('name', '?')} ({kind})", markup=False
        )
        if os.environ.get(TOKEN_VAR, "").strip():
            self.notify(f"{TOKEN_VAR} is set and wins at the next start", severity="warning")
        if done:
            done()

    def _startup_checks(self, progress: deploy.Progress) -> _Startup:
        """Everything the mod list needs at start; runs in a thread. Problems are collected."""
        result = _Startup()
        self.library.reload(progress)
        try:
            result.rolled_back = deploy.rollback(self.config.dirs.deployed_file)
        except (deploy.DeployError, OSError, ValueError) as exc:
            result.errors.append(str(exc))
        user_dir = self.config.game_user_dir
        if user_dir and user_dir.is_dir():
            # after the rollback: an unfinished apply's files are not foreign
            progress("Checking the game directories", 0, 1)
            try:
                result.foreign = deploy.unmanaged(
                    user_dir, self.config.dirs.deployed_file, self.config.game_install_dir
                )
                result.adoptable = adopt.find(
                    self.library,
                    user_dir,
                    self.config.dirs.deployed_file,
                    self.config.game_install_dir,
                    entries=result.foreign,
                ).file_count
            except (deploy.DeployError, addins.AddInsError, OSError) as exc:
                result.errors.append(str(exc))
            progress("Checking the game directories", 1, 1)
        try:
            result.plan = deploy.build_plan(self.library, result.foreign, progress)
            progress("Comparing with the last apply", 0, 1)
            result.states = self._states(result.plan, result.foreign)
            progress("Comparing with the last apply", 1, 1)
        except (pathops.PathOpError, OSError) as exc:
            result.errors.append(str(exc))
        return result

    async def listen(self) -> None:
        """Become the instance that the nxm:// handler forwards links to, if there is none."""
        directory = self.config.runtime_dir
        if directory is None:
            return
        lock = ipc.InstanceLock(directory)
        if not lock.acquire():
            return  # another instance is already listening
        self._lock = lock
        try:
            self._server = await ipc.serve(directory, self.receive_link)
        except OSError as exc:
            self.error(f"cannot listen for nxm:// links: {exc}")

    async def on_unmount(self) -> None:
        if self._server and self.config.runtime_dir:
            await ipc.stop(self._server, self.config.runtime_dir)
        if self._lock:
            self._lock.release()
        if self.nexus:
            await self.nexus.aclose()

    def addin_rows(self) -> list[tuple[AddIn, str]]:
        """AddIns registered with the game that are not ours: official DLC and foreign ones."""
        if not self.config.game_user_dir:
            return []
        try:
            registered = addins.list_registered(self.config.game_user_dir)
        except addins.AddInsError as exc:
            if not self._addins_error_shown:
                self._addins_error_shown = True
                self.error(exc)
            return []
        managed = {uid for mod in self.library.mods.values() for uid in mod.addin_uids}
        with contextlib.suppress(deploy.DeployError):
            record = deploy.load_record(self.config.dirs.deployed_file) or {}
            managed |= set(record.get("addins", []))
        shipped = addins.shipped_uids(self.config.game_install_dir)
        rows = []
        for addin in registered:
            kind = addins.classify(addin, managed, shipped)
            hidden = kind == addins.OFFICIAL and self.library.profile.hide_official
            if kind != addins.MANAGED and not hidden:
                rows.append((addin, kind))
        return rows

    @staticmethod
    def _cells(enabled: bool, cells: tuple[str, ...]) -> list[Text]:
        """Table cells with the `On` mark inserted; disabled rows are dimmed."""
        number, *rest = cells
        style = "" if enabled else "dim"
        return [
            Text(cell, style=style + (" red" if cell == ENDORSED else ""))
            for cell in (number, ENABLED if enabled else "", *rest)
        ]

    def _dead_ops_note(self, mod: Mod) -> str:
        """Says that some of the mod's file rules name no file (any more)."""
        try:
            dead = len(self.library.dead_ops(mod)) if mod.ops else 0
        except pathops.PathOpError:
            return ""  # _ignored_note shows "?" for it
        return f"{dead} file rule(s) match nothing" if dead else ""

    def _ignored_note(self, mod: Mod) -> str:
        """How many of the mod's files are not installed (ignore patterns and excludes)."""
        try:
            left_out = len(self.library.selection(mod)[1])
        except pathops.PathOpError:
            return "?"
        return str(left_out) if left_out else ""

    def _options_note(self, mod: Mod) -> str:
        """Says that a mod has package options, and how many differ from the defaults."""
        keys = [key for package in self.library.options(mod) for key in package.keys]
        if not keys:
            return ""
        changed = sum(not key.is_default(mod.options) for key in keys)
        return f"options ({changed} changed)" if changed else "options"

    def _mods_named(self, ids: set[str]) -> str:
        """A single mod by name, several counted."""
        if len(ids) == 1:
            (mod_id,) = ids
            return self.library.mods[mod_id].name
        return f"{len(ids)} mods"

    def _effect_notes(self, plan: deploy.Plan) -> dict[str, str]:
        """Notes for enabled mods that deploy no file of their own."""
        notes = {}
        for mod_id in plan.no_effect:
            same = plan.same_files.get(mod_id)
            notes[mod_id] = f"no effect: same files as {self._mods_named(same)}" if same else ""
            notes[mod_id] = notes[mod_id] or "no effect"
        own = {planned.mod_id for planned in plan.files}
        for mod_ids in plan.merged.values():
            notes.update((mod_id, "merged") for mod_id in mod_ids if mod_id not in own)
        return notes

    def _overwrite_notes(self, beats: set[str], beaten_by: set[str]) -> list[str]:
        """Which mods this one overwrites files of, and which overwrite its files.

        A single mod is named, several are counted.
        """
        mods = self._mods_named
        notes = [f"overwrites {mods(beats)}"] if beats else []
        if deploy.UNMANAGED in beaten_by:
            notes.append("overwritten by unmanaged files")
            beaten_by = beaten_by - {deploy.UNMANAGED}
        if beaten_by:
            notes.append(f"overwritten by {mods(beaten_by)}")
        return notes

    def refresh_table(
        self,
        select: str | None = None,
        *,
        plan: deploy.Plan | None = None,
        states: dict[str, str] | None = None,
    ) -> None:
        """Rebuild the mod list; `plan` and `states` if they were worked out already."""
        selected = select or (entry.id if (entry := self.current_entry()) else None)
        try:
            if plan is None:
                plan = deploy.build_plan(self.library, self.foreign)
            overwrites = plan.overwrites()
            effect = self._effect_notes(plan)
            if states is None:
                states = self._states(plan, self.foreign)
        except (pathops.PathOpError, OSError) as exc:
            overwrites, states, effect = {}, {}, {}
            self.notify(str(exc), severity="error", markup=False)
        self._pending = sum(state != deploy.APPLIED for state in states.values())
        self._rows = []
        shipped = addins.shipped_uids(self.config.game_install_dir)
        for addin, kind in self.addin_rows():
            source = "game" if addin.uid.casefold() in shipped else "user dir"
            cells = ("", addin.name, addin.version, "", kind, source, "", "", "")
            row = _Row(None, f"addin:{addin.uid}", self._cells(addin.enabled, cells), (addin.name,))
            self._rows.append(row)
        for index, (entry, mod) in enumerate(self.library.ordered(), 1):
            state = states.get(mod.id, deploy.APPLIED)
            notes = [state] if state != deploy.APPLIED else []
            notes += [note] if (note := effect.get(mod.id)) else []
            notes += self._overwrite_notes(*overwrites.get(mod.id, (set(), set())))
            notes += ["update"] if mod.id in self.updates else []
            notes += [note] if (note := self._options_note(mod)) else []
            notes += [note] if (note := self._dead_ops_note(mod)) else []
            cells = (
                str(index),
                mod.name,
                mod.version,
                entry.group,
                mod.kind,
                f"nexus:{mod.nexus.mod_id}" if mod.nexus else "local",
                ENDORSED if mod.nexus and mod.nexus.endorsed else "",
                self._ignored_note(mod),
                ", ".join(notes),
            )
            cells = self._cells(entry.enabled, cells)
            self._rows.append(_Row(mod.id, mod.id, cells, (mod.name, entry.group)))
        if select and not any(
            row.mod_id == select and self._matches(*row.texts) for row in self._rows
        ):
            self._set_filter("")  # never hide the mod that was just added or changed
        self._show_rows(selected)

    def _show_rows(self, selected: str | None = None) -> None:
        """Fill the table with the rows the filter lets through; keeps the cursor on `selected`."""
        table = self.query_one("#mods", DataTable)
        table.clear()
        self._row_ids = []
        for row in self._rows:
            if self._matches(*row.texts):
                self._row_ids.append(row.mod_id)
                table.add_row(*row.cells, key=row.key)
        mod_rows = [row for row, mod_id in enumerate(self._row_ids) if mod_id is not None]
        if selected is not None and selected in self._row_ids:
            table.move_cursor(row=self._row_ids.index(selected))
        elif selected is None and mod_rows:
            table.move_cursor(row=mod_rows[-1])  # start on the last mod, the newest
        elif mod_rows:
            table.move_cursor(row=mod_rows[0])  # the selected mod is filtered out: first match
        self.refresh_status()

    def _matches(self, *texts: str) -> bool:
        wanted = self.filter_text.casefold()
        return not wanted or any(wanted in text.casefold() for text in texts)

    def _set_filter(self, text: str) -> None:
        """Change the filter text; the input shows it and is hidden while there is none."""
        self._stop_filter_timer()
        self.filter_text = text.strip()
        box = self.query_one("#filter", Input)
        if box.value.strip() != self.filter_text:
            box.value = self.filter_text
        if not self.filter_text and self.focused is not box:
            box.display = False

    def refresh_status(self) -> None:
        if self.nexus is None:
            account = "no API token"
        elif self.account is None:
            account = "..."
        else:
            kind = "premium" if self.account.get("is_premium") else "free"
            account = f"{self.account.get('name', '?')} ({kind})"
        if not self.config.dirs.deployed_file.exists():
            deployed = "no"
        elif self._pending:
            deployed = f"yes, {self._pending} mod(s) to apply"
        else:
            deployed = "yes, up to date"
        status = f"Nexus: {account}  |  Applied: {deployed}"
        if not self.config.game_user_dir:  # worth a place only while it is a problem
            status = f"Game user folder not found (set it in the settings, s)  |  {status}"
        if self.filter_text:
            shown = sum(mod_id is not None for mod_id in self._row_ids)
            status = (
                f"Filter: {self.filter_text} ({shown} of {len(self.library.mods)})  |  {status}"
            )
        self.query_one("#status", Static).update(status)

    def _states(self, plan: deploy.Plan, foreign: list[tuple[str, Path]] | None) -> dict[str, str]:
        """Each mod's state against the last apply; with none, every enabled mod is not applied."""
        if not self.config.dirs.deployed_file.exists():  # never applied, or unapplied
            return deploy.compare(plan, None, foreign).mods
        record = self._record()
        return deploy.compare(plan, record, foreign).mods if record else {}  # unreadable record

    def _record(self) -> dict | None:
        """The last apply's record; None if nothing is applied or it cannot be read."""
        try:
            return deploy.load_record(self.config.dirs.deployed_file)
        except deploy.DeployError:
            return None

    def current_entry(self) -> ProfileEntry | None:
        row = self.query_one("#mods", DataTable).cursor_row
        mod_id = self._row_ids[row] if 0 <= row < len(self._row_ids) else None
        return self.library.profile.entry(mod_id) if mod_id else None

    def current_mod(self) -> Mod | None:
        entry = self.current_entry()
        return self.library.mods[entry.id] if entry else None

    def error(self, exc: Exception | str) -> None:
        self.notify(str(exc), severity="error", timeout=10, markup=False)

    # -- profile actions --------------------------------------------------

    def action_toggle(self) -> None:
        if entry := self.current_entry():
            entry.enabled = not entry.enabled
            self.library.save_profile()
            self.refresh_table()

    def action_toggle_official(self) -> None:
        profile = self.library.profile
        profile.hide_official = not profile.hide_official
        self.library.save_profile()
        self.refresh_table()

    def action_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.display = True
        box.focus()

    def action_clear_filter(self) -> None:
        if not self.filter_text and not self.query_one("#filter").display:
            return
        self.query_one("#mods").focus()
        self.query_one("#filter").display = False
        entry = self.current_entry()
        self._set_filter("")
        self._show_rows(entry.id if entry else None)

    @on(Input.Changed, "#filter")
    def filter_changed(self) -> None:
        """Filter once typing pauses: every key press would redraw the whole list."""
        self._stop_filter_timer()
        self._filter_timer = self.set_timer(FILTER_DELAY, self._apply_filter)

    def _apply_filter(self) -> None:
        self._stop_filter_timer()
        text = self.query_one("#filter", Input).value.strip()
        if text != self.filter_text:
            self.filter_text = text
            entry = self.current_entry()
            self._show_rows(entry.id if entry else None)

    def _stop_filter_timer(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
            self._filter_timer = None

    @on(Input.Submitted, "#filter")
    def filter_submitted(self) -> None:
        """Back to the list; the filter stays."""
        self._apply_filter()  # at once, without waiting for the delay
        self.query_one("#mods").focus()
        self.query_one("#filter").display = bool(self.filter_text)

    def action_move(self, delta: int) -> None:
        if self.filter_text:
            self.notify("Clear the filter (esc) to move mods")
            return
        entry = self.current_entry()
        if entry and self.library.profile.move(entry.id, delta):
            self.library.save_profile()
            self.refresh_table(select=entry.id)

    def action_rename(self) -> None:
        """Change a mod's display name. Its id, and with it its folder names, stay the same."""
        mod = self.current_mod()
        if not mod:
            return

        def done(name: str | None) -> None:
            if name and name != mod.name:
                mod.name = name
                self.library.save_mod(mod)
                self.refresh_table()

        self.push_screen(TextPromptScreen("Rename mod", mod.name), done)

    def action_group(self) -> None:
        entry = self.current_entry()
        if not entry:
            return

        def done(group: str | None) -> None:
            if group is not None:
                entry.group = group
                self.library.save_profile()
                self.refresh_table()

        groups = sorted({e.group for e in self.library.profile.mods if e.group}, key=str.casefold)
        self.push_screen(GroupScreen(entry.group, groups), done)

    def action_options(self) -> None:
        """Choose the variants an override package offers."""
        mod = self.current_mod()
        if not mod:
            return
        if not any(package.keys for package in self.library.options(mod)):
            self.notify(f"{mod.name} has no options", markup=False)
            return
        self.push_screen(OptionsScreen(self.library, mod), lambda _: self.refresh_table())

    @work
    async def action_items(self) -> None:
        """List the items the selected mod adds."""
        mod = self.current_mod()
        if not mod:
            return
        try:
            found = await self.run_with_progress(
                "Reading items",
                moditems.collect,
                self.library,
                mod,
                self.config.game_install_dir,
                self.game_data,
                self.config.language,
            )
        except (pathops.PathOpError, MetadataError, OSError) as exc:
            self.error(exc)
            return
        for problem in found.problems[:3]:
            self.notify(problem, severity="warning", markup=False)
        if not found.added and not found.replaced:
            self.notify(f"{mod.name} has no items", markup=False)
            return
        notes = []
        if found.replaced:
            more = "more " if found.added else ""
            notes.append(f"{found.replaced} {more}replace items of the game")
        title = f"{len(found.added)} item(s) added by {mod.name}"
        self.push_screen(ItemsScreen(title, found.added, notes))

    def action_edit_paths(self) -> None:
        mod = self.current_mod()
        if not mod:
            return

        def done(ops: list[PathOp] | None) -> None:
            if ops is not None:
                mod.ops = ops
                self.library.save_mod(mod)
                self.refresh_table()

        base = self.library.default_targets(mod, ignored=True)
        ignored = {source for source in base.values() if self.library.ignore.matches(source)}
        screen = PathOpsScreen(mod, base, files_dir=self.library.files_dir(mod.id), ignored=ignored)
        self.push_screen(screen, done)

    def action_remove(self) -> None:
        mod = self.current_mod()
        if not mod:
            return

        def done(confirmed: bool | None) -> None:
            if confirmed:
                self.library.remove(mod.id)
                self.updates.discard(mod.id)
                self.refresh_table()

        message = f"Remove {mod.name!r} from the library?\nThe archive in downloads/ is kept."
        self.push_screen(ConfirmScreen(message), done)

    # -- importing --------------------------------------------------------

    def action_import_file(self) -> None:
        def done(path: str | None) -> None:
            if path:
                self.import_file(Path(path))

        self.push_screen(TextPromptScreen("Import archive", placeholder="/path/to/mod.zip"), done)

    @staticmethod
    def _again_question(mods: list[Mod]) -> str:
        """Asks whether to add mods that are already in the library once more."""
        names = "\n".join(f"{mod.name} {mod.version}".rstrip() for mod in mods)
        if len(mods) == 1:
            return f"{names}\nis already in the library.\n\nAdd it again as another mod?"
        return f"{names}\nare already in the library.\n\nAdd them again as other mods?"

    @work
    async def import_file(self, path: Path) -> None:
        try:
            existing = await asyncio.to_thread(self.library.find_archive, path)
            question = existing and ConfirmScreen(self._again_question([existing]))
            if question and not await self.push_screen_wait(question):
                return
            mod = await asyncio.to_thread(self.library.import_archive, path)
        except (LibraryError, OSError) as exc:
            self.error(exc)
            return
        linked = self.nexus is not None and await link_to_nexus(self.nexus, self.library, mod)
        self.refresh_table(select=mod.id)
        self.notify(f"Imported {mod.name}" + (" (found on Nexus)" if linked else ""), markup=False)
        if linked:
            self.load_endorsements()

    def action_update_from_file(self) -> None:
        mod = self.current_mod()
        if not mod:
            return
        if mod.nexus:
            self.notify(f"{mod.name} is from Nexus: u updates it", markup=False)
            return

        def done(path: str | None) -> None:
            if path:
                self.update_from_file(mod, Path(path))

        title = f"Update {mod.name} from archive"
        self.push_screen(TextPromptScreen(title, placeholder="/path/to/mod.zip"), done)

    @work
    async def update_from_file(self, mod: Mod, path: Path) -> None:
        try:
            await asyncio.to_thread(self.library.replace_archive, mod, path)
        except (LibraryError, OSError) as exc:
            self.error(exc)
            return
        self.refresh_table(select=mod.id)
        self._notify_updated(mod)

    def _notify_updated(self, mod: Mod) -> None:
        self.notify(f"Updated {mod.name}", markup=False)
        if note := self._dead_ops_note(mod):
            message = f"{mod.name}: {note} any more (e → Files)"
            self.notify(message, severity="warning", markup=False)

    # -- nexus ------------------------------------------------------------

    @work
    async def load_account(self) -> None:
        try:
            self.account = await self.nexus.validate()
        except NexusError as exc:
            self.error(exc)
            return
        self.refresh_status()
        self.load_endorsements()

    @work(exclusive=True, group="endorsements")
    async def load_endorsements(self, recheck: bool = False) -> None:
        """Ask Nexus for the endorsement of mods not checked yet (`recheck`: of all mods)."""
        if not self.nexus:
            return
        nexus_mods = [mod.nexus for mod in self.library.mods.values() if mod.nexus]
        # a mod of the same Nexus mod as a checked one shares its status
        known = {info.mod_id: info.endorsed for info in nexus_mods if info.endorsed is not None}
        unchecked = {info.mod_id for info in nexus_mods if info.endorsed is None}
        ask = {info.mod_id for info in nexus_mods} if recheck else unchecked - known.keys()
        statuses = {mod_id: known[mod_id] for mod_id in unchecked & known.keys()}
        try:
            if ask:
                statuses |= await self.nexus.endorsed(ask)
            changed = self.library.set_endorsed(statuses)
        except (NexusError, OSError) as exc:
            self.error(f"Cannot check your endorsements: {exc}")
            return
        if changed:
            self.refresh_table()

    @work(exclusive=True, group="endorse")
    async def action_endorse(self) -> None:
        """Endorse the selected mod on Nexus, or take the endorsement back."""
        mod = self.current_mod()
        if not mod:
            return
        if not self.nexus:
            self.error(f"No Nexus API token: {token_hint()}")
            return
        if not mod.nexus:
            self.error(f"{mod.name} is not from Nexus")
            return
        mod_id = mod.nexus.mod_id
        endorsed = bool(mod.nexus.endorsed)
        try:
            if endorsed:
                await self.nexus.abstain(mod_id, mod.version)
            else:
                await self.nexus.endorse(mod_id, mod.version)
        except NexusError as exc:
            self.error(exc)
            return
        verb = "Took back the endorsement of" if endorsed else "Endorsed"
        try:
            self.library.set_endorsed({mod_id: not endorsed})
        except OSError as exc:
            self.error(exc)
        self.refresh_table()
        self.notify(f"{verb} {mod.name}", markup=False)

    def action_open_page(self) -> None:
        """Open the selected mod's page on Nexus in the browser."""
        mod = self.current_mod()
        if not mod:
            return
        if not mod.nexus:
            self.notify(f"{mod.name} did not come from Nexus", markup=False)
            return
        self.open_url(f"https://www.nexusmods.com/{mod.nexus.game}/mods/{mod.nexus.mod_id}")

    def action_add_nexus(self) -> None:
        if not self.nexus:
            self.error(f"No Nexus API token: {token_hint()}")
            return

        premium = bool(self.account and self.account.get("is_premium"))
        go = self.get_files

        def done(choice: tuple[int, list[int], NxmLink | None] | None) -> None:
            if not choice:
                return
            mod_id, file_ids, link = choice
            again = [mod for f in file_ids if (mod := self.library.find_nexus(mod_id, f))]
            if not again:
                go(mod_id, file_ids, link)
                return

            def answered(yes: bool | None) -> None:
                wanted = [f for f in file_ids if yes or not self.library.find_nexus(mod_id, f)]
                if wanted:
                    go(mod_id, wanted, link)

            self.push_screen(ConfirmScreen(self._again_question(again)), answered)

        installed = {
            (mod.nexus.mod_id, mod.nexus.file_id) for mod in self.library.mods.values() if mod.nexus
        }
        self.push_screen(NexusAddScreen(self.nexus, premium, installed), done)

    def get_files(self, mod_id: int, file_ids: list[int], link: NxmLink | None = None) -> None:
        """Install Nexus files: downloaded right away with premium or a link, else through
        the download pages, whose "Slow download" hands the links to the nxm handler."""
        if link is not None or (self.account and self.account.get("is_premium")):
            for file_id in file_ids:
                self.install(mod_id, file_id, link)
            return
        for file_id in file_ids:
            if self.library.find_nexus(mod_id, file_id):
                self._again.add((mod_id, file_id))  # asked already: not again on arrival
            self.open_url(download_page(mod_id, file_id))
        self.notify(
            f'Opened {len(file_ids)} download page(s): click "Slow download" on each',
            markup=False,
        )

    def receive_link(self, url: str) -> str | None:
        """Start downloading an nxm:// link. Returns an error message if it is unusable."""
        try:
            link = parse_nxm(url)
        except NexusError as exc:
            return str(exc)
        if link.game != GAME:
            return f"that link is for {link.game!r}, not {GAME!r}"
        if not self.nexus:
            return f"no Nexus API token: {token_hint()}"
        key = (link.mod_id, link.file_id)
        existing = self.library.find_nexus(*key)
        if existing is None or key in self._again:
            self._again.discard(key)
            self.install(link.mod_id, link.file_id, link)
            return None

        def answered(yes: bool | None) -> None:
            if yes:
                self.install(link.mod_id, link.file_id, link)

        self.push_screen(ConfirmScreen(self._again_question([existing])), answered)
        return None

    @work
    async def install(self, mod_id: int, file_id: int, link: NxmLink | None = None) -> None:
        panel = self.query_one("#downloads")
        row = DownloadRow(f"Nexus mod {mod_id}")
        await panel.mount(row)
        panel.display = True
        try:
            mod, updated = await install_from_nexus(
                self.nexus,
                self.library,
                mod_id,
                file_id,
                link=link,
                progress=row.set_progress,
                started=row.set_title,
            )
        except (NexusError, LibraryError, OSError) as exc:
            self.error(exc)
            return
        finally:
            await row.remove()
            panel.display = bool(panel.children)
        self.updates.discard(mod.id)
        self.refresh_table(select=mod.id)
        if updated:
            self._notify_updated(mod)
        else:
            self.notify(f"Installed {mod.name}", markup=False)
        if daolib.is_daolib(mod) and not updated:
            self.show_wine_advice()
        self.load_endorsements()  # the new mod's; a sibling's status costs no request

    @work(exclusive=True, group="updates")
    async def action_check_updates(self) -> None:
        if not self.nexus:
            self.error(f"No Nexus API token: {token_hint()}")
            return
        self.load_endorsements(recheck=True)  # also picks up endorsements given on the website
        listings: dict[int, dict] = {}
        self.updates = set()
        try:
            for mod in list(self.library.mods.values()):
                if not mod.nexus:
                    continue
                if mod.nexus.mod_id not in listings:
                    listings[mod.nexus.mod_id] = await self.nexus.files(mod.nexus.mod_id)
                if (
                    newest_file_id(listings[mod.nexus.mod_id], mod.nexus.file_id)
                    != mod.nexus.file_id
                ):
                    self.updates.add(mod.id)
        except NexusError as exc:
            self.error(exc)
        self.refresh_table()
        self.notify(f"{len(self.updates)} update(s) available")

    @work(exclusive=True, group="updates")
    async def action_update(self) -> None:
        mod = self.current_mod()
        if not mod or not mod.nexus or not self.nexus:
            return
        try:
            listing = await self.nexus.files(mod.nexus.mod_id)
        except NexusError as exc:
            self.error(exc)
            return
        newest = newest_file_id(listing, mod.nexus.file_id)
        if newest == mod.nexus.file_id:
            self.notify(f"{mod.name} is up to date", markup=False)
            return
        self.install(mod.nexus.mod_id, newest)

    # -- deployment -------------------------------------------------------

    def action_conflicts(self) -> None:
        """Show the files the selected mod shares with other mods, and whose copy wins."""
        if mod := self.current_mod():
            self.show_conflicts(mod)

    def show_conflicts(self, mod: Mod | None = None) -> None:
        """The conflict report: for one mod, or for the whole library."""
        try:
            plan = deploy.build_plan(self.library, self.foreign)
        except (pathops.PathOpError, MetadataError, OSError) as exc:
            self.error(exc)
            return
        if report.has_conflicts(self.library, plan, mod.id if mod else None):
            self.push_screen(
                ConflictsScreen(self.library, mod, self.foreign), lambda _: self.refresh_table()
            )
        elif mod:
            self.notify(f"{mod.name} has no conflicts", markup=False)
        else:
            self.notify("No conflicts")

    def action_apply(self) -> None:
        user_dir = self.config.game_user_dir
        if not user_dir:
            self.error("Game user folder not found: set it in the settings (s)")
            return
        self.refresh_foreign()
        try:
            plan = deploy.build_plan(self.library, self.foreign)
        except (pathops.PathOpError, MetadataError, OSError) as exc:
            self.error(exc)
            return
        changes = deploy.compare(plan, self._record(), self.foreign)
        where = str(user_dir)
        if any(pathops.in_game_dir(planned.target) for planned in plan.files):
            where += f"\nand {self.config.game_install_dir or '(game install folder not found)'}"
        lines = [
            f"Apply to\n{where} ?\n\n{changes.write} file(s) to write, {changes.remove} to"
            f" remove, {changes.unchanged} unchanged"
        ]
        lines += [f"\nwarning: {warning}" for warning in plan.warnings]
        lines += [
            f"\n{target.rpartition('/')[2]} merged from {len(mods)} mods"
            for target, mods in plan.merged.items()
        ]
        if len(plan.addins) > 5:
            lines.append(f"\n{len(plan.addins)} AddIns")
        elif plan.addins:
            lines.append(f"\nAddIns: {', '.join(addin.name for addin in plan.addins)}")
        if conflicts := plan.conflicts:
            lines.append(f"\n{len(conflicts)} file(s) overwritten by a later mod (v shows them)")

        def done(confirmed: bool | None) -> None:
            if confirmed:
                self.run_apply(plan, user_dir)

        self.push_screen(ConfirmScreen("\n".join(lines)), done)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool:
        """No key does anything while a long operation runs: not even quit.

        And while the filter is being typed, keys are text, not commands.
        """
        if self.focused is not None and self.focused.id == "filter":
            return action == "clear_filter"
        return not self._busy

    async def run_with_progress(
        self, title: str, operation: Callable[..., T], *args: object, splash: bool = False
    ) -> T:
        """Run a blocking operation in a thread behind a progress dialog.

        `operation` is called with `args` plus a progress callback as its last argument.
        With `splash`, the dialog shows the program's banner.
        """
        screen = ProgressScreen(title, splash=splash)
        self._busy = True
        await self.push_screen(screen)
        last, shown = 0.0, ""

        def progress(phase: str, done: int, total: int) -> None:
            nonlocal last, shown
            now = time.monotonic()
            # do not flood the UI with updates, but never skip the start or end of a phase
            if phase != shown or done >= total or now - last >= 0.05:
                last, shown = now, phase
                self.call_from_thread(screen.advance, phase, done, total)

        try:
            return await asyncio.to_thread(operation, *args, progress)
        finally:
            self._busy = False
            await screen.dismiss()

    @work
    async def run_apply(self, plan: deploy.Plan, user_dir: Path) -> None:
        deployed_file = self.config.dirs.deployed_file
        install_dir = self.config.game_install_dir

        def apply(
            progress: deploy.Progress,
        ) -> tuple[deploy.ApplyResult, str | None, textures.Summary]:
            note = itemlists.fill(plan, install_dir, user_dir, deployed_file, progress)
            reduced = textures.limit(plan, self.config.max_texture_size, progress)
            result = deploy.apply(plan, user_dir, deployed_file, progress, install_dir=install_dir)
            return result, note, reduced

        try:
            result, note, reduced = await self.run_with_progress("Applying mods", apply)
        except (deploy.DeployError, OSError, ValueError) as exc:
            self.error(exc)
            return
        finally:
            self.refresh_status()
        linked = f" ({result.linked} linked)" if result.linked else ""
        message = (
            f"Applied: wrote {result.written} file(s){linked}, removed {result.removed},"
            f" {result.unchanged} unchanged"
        )
        if result.kept:
            message += f", left {len(result.kept)} file(s) changed by hand alone"
        if result.unregistered:
            message += f", unregistered {', '.join(result.unregistered)}"
        self.refresh_foreign()
        self.refresh_table()
        if result.skipped:
            names = ", ".join(path.rpartition("/")[2] for path in result.skipped[:4])
            more = ", …" if len(result.skipped) > 4 else ""
            message += f", left {len(result.skipped)} existing file(s) untouched: {names}{more}"
            if not all(pathops.in_game_dir(path) for path in result.skipped):
                message += " (t → Adopt takes them over)"
        self.notify(message, markup=False)
        for text in (note, reduced.note()):
            if text:
                self.notify(text, markup=False)
        if warning := reduced.warning():
            self.notify(warning, severity="warning", timeout=10, markup=False)
        if advice := self.wine_advice([planned.target for planned in plan.files]):
            names = ", ".join(f"{name}.dll" for name in advice.missing)
            self.notify(
                f"Proton ignores the mods' {names} without WINEDLLOVERRIDES in the launch"
                " options: t → Check the Proton launch options",
                severity="warning",
                timeout=15,
                markup=False,
            )
        if result.library_changed:
            await self.offer_restore(result.library_changed, reapply=True)

    async def offer_restore(self, changed: dict[str, list[str]], *, reapply: bool) -> None:
        """Offer to restore library files that were changed through a hard link in the game.

        With `reapply`, also offer to put the originals back into the game.
        """
        mods = [self.library.mods[mod_id] for mod_id in changed if mod_id in self.library.mods]
        if not mods:
            return
        paths = [path for mod in mods for path in changed[mod.id]]
        lines = [
            "These applied files were changed outside dao-modman. They are hard links to the",
            "library, so the library's copies changed with them:",
            "",
            *[f"  {path}" for path in paths[:4]],
        ]
        if len(paths) > 4:
            lines.append(f"  … and {len(paths) - 4} more")
        names = ", ".join(mod.name for mod in mods)
        lines += ["", f"Restore {names} from the downloaded archive?"]
        if not await self.push_screen_wait(ConfirmScreen("\n".join(lines))):
            return
        restored: list[Mod] = []
        for mod in mods:
            try:
                await self.run_with_progress(
                    f"Restoring {mod.name}", lambda _progress, mod=mod: self.library.restore(mod)
                )
            except (LibraryError, OSError) as exc:
                self.error(exc)
                continue
            restored.append(mod)
        self.refresh_table()
        if not restored:
            return
        message = f"Restored {', '.join(mod.name for mod in restored)} from the archive"
        user_dir = self.config.game_user_dir
        reset = [path for mod in restored for path in changed[mod.id]]
        question = (
            f"Also put the original {len(reset)} file(s) back into the game?"
            "\n\nYour changes to them are lost."
        )
        if not (reapply and user_dir and await self.push_screen_wait(ConfirmScreen(question))):
            self.notify(message)
            return
        install_dir = self.config.game_install_dir
        for rel in reset:
            if pathops.in_game_dir(rel) and not install_dir:
                continue
            path = (install_dir if pathops.in_game_dir(rel) else user_dir) / rel
            if path.is_file() and not path.is_symlink():
                path.unlink()
        self.notify(message)
        self.action_apply()  # puts the originals in, after the usual confirmation

    def action_unapply(self) -> None:
        self.start_unapply()

    @staticmethod
    def _foreign_message(foreign: deploy.Foreign) -> str:
        lines = ["The mod directories contain things that dao-modman does not manage:", ""]
        if foreign.unmanaged:
            lines.append(f"  {len(foreign.unmanaged)} file(s) it has no record of, for example")
            lines += [f"    {path}" for path in foreign.unmanaged[:4]]
        if foreign.modified:
            lines.append(f"  {len(foreign.modified)} applied file(s) that were changed since")
            lines += [f"    {path}" for path in foreign.modified[:4]]
        if foreign.addins:
            lines.append(f"  AddIns registered by something else: {', '.join(foreign.addins)}")
        lines += ["", "A plain unapply leaves them where they are."]
        return "\n".join(lines)

    @work
    async def start_unapply(self) -> None:
        """Unapply, first asking what to do about anything else in the mod directories."""
        applied = self.config.dirs.deployed_file.exists()
        user_dir = self.config.game_user_dir
        foreign = deploy.Foreign()
        if user_dir and user_dir.is_dir():
            try:
                foreign = await self.run_with_progress(
                    "Checking the mod directories",
                    deploy.scan,
                    user_dir,
                    self.config.dirs.deployed_file,
                    self.config.game_install_dir,
                )
            except (deploy.DeployError, addins.AddInsError, OSError, ValueError) as exc:
                self.error(exc)
                return
        if not foreign:
            if not applied:
                self.notify("Nothing is applied")
            elif await self.push_screen_wait(
                ConfirmScreen("Remove all applied mod files from the game?")
            ):
                await self.unapply(clean=False)
            return
        choice = await self.push_screen_wait(UnapplyScreen(self._foreign_message(foreign)))
        if choice == "all":
            await self.unapply(clean=True)
        elif choice == "ours" and applied:
            await self.unapply(clean=False)
        elif choice == "ours":
            self.notify("Nothing is applied")

    async def unapply(self, *, clean: bool) -> None:
        """Remove our files; with `clean`, everything else in the mod directories too."""
        deployed_file = self.config.dirs.deployed_file
        try:
            result = await self.run_with_progress(
                "Removing applied mods", deploy.unapply, deployed_file
            )
            cleaned = 0
            if clean and self.config.game_user_dir:
                cleaned = await asyncio.to_thread(
                    deploy.clean,
                    self.config.game_user_dir,
                    deployed_file,
                    self.config.game_install_dir,
                )
        except (deploy.DeployError, addins.AddInsError, OSError, ValueError) as exc:
            self.error(exc)
            return
        finally:
            self.refresh_foreign()
            self.refresh_table()
        message = f"Removed {result.removed} applied file(s)"
        if clean:
            message += f" and {cleaned} that dao-modman did not manage"
        elif result.kept:
            message += f", kept {len(result.kept)} modified file(s)"
        self.notify(message)
        if result.library_changed:
            await self.offer_restore(result.library_changed, reapply=False)

    def action_keys(self) -> None:
        """Show every key; the footer only lists the everyday ones."""
        self.push_screen(KeysScreen(key_overview()))

    def action_launch(self) -> None:
        """Start the game: with launch_command from config.toml, through Steam, or its exe."""
        config = self.config
        if config.game_install_dir:
            try:  # Steam puts its own executable back on updates
                if note := laa.on_launch(config.game_install_dir, config.dirs.data):
                    severity = "information" if note == laa.REAPPLIED else "warning"
                    self.notify(note, severity=severity, timeout=10)
            except laa.LaaError as exc:
                self.error(exc)
        try:
            launch.launch(config.game_app_id, config.launch_command, config.game_install_dir)
        except launch.LaunchError as exc:
            self.error(exc)
            return
        enabled = any(entry.enabled for entry in self.library.profile.mods)
        if enabled and not self.config.dirs.deployed_file.exists():
            self.notify("Launching the game - note: your mods are not applied", severity="warning")
        else:
            self.notify("Launching the game")

    # -- tools ------------------------------------------------------------

    def action_tools(self) -> None:
        install_dir = self.config.game_install_dir
        try:
            state = laa.status(install_dir) if install_dir else "game install dir not found"
        except laa.LaaError as exc:
            state = str(exc)
        tools = [("laa_restore", "Restore the original game executable")]
        if state != laa.PATCHED:
            again = (
                " again from the saved copy"
                if laa.kept_exe(self.config.dirs.data).is_file()
                else ""
            )
            tools.insert(0, ("laa_patch", f"Apply the LAA (4 GB) patch{again} - currently {state}"))
        limit = self.config.max_texture_size
        current = textures.LIMITS.get(limit, f"{limit} px")
        tools.append(("texture_size", f"Limit the size of textures - currently {current}"))
        tools.append(("conflicts", "Show all conflicts"))
        tools.append(("adopt", "Adopt files not managed by dao-modman"))
        if (mod := self.library.daolib) is None:
            tools.append(("daolib_install", "Install DAOLib, the loader of native plugins"))
        if not daolib.WINDOWS:
            what = f"DAOLib {mod.version}".rstrip() if mod else "native DLL mods"
            tools.append(("daolib_check", f"Check the Proton launch options for {what}"))
        try:
            console_on = bool(install_dir) and console.is_enabled(install_dir)
        except console.ConsoleError:
            console_on = False
        if console_on:
            tools.append(("console_disable", "Disable the developer console"))
        else:
            tools.append(("console_enable", "Enable the developer console"))

        tools.append(("chargen", "Check the character creator list (chargenmorphcfg.xml)"))
        version = updates.installed()
        tools.append(("update", f"Check for a new version of dao-modman (this is {version})"))

        def done(tool: str | None) -> None:
            if tool == "update":
                self.check_for_update(manual=True)
            elif tool == "chargen":
                self.show_chargen_report()
            elif tool == "texture_size":
                self.choose_texture_size()
            elif tool == "conflicts":
                self.show_conflicts()
            elif tool == "adopt":
                self.start_adopt()
            elif tool == "laa_patch":
                self.patch_laa()
            elif tool == "daolib_install":
                self.install_daolib()
            elif tool == "daolib_check":
                self.show_wine_advice(always=True)
            elif tool:
                self.run_tool(tool)

        self.push_screen(ChoiceScreen("Tools", tools), done)

    @work(exclusive=True, group="daolib")
    async def install_daolib(self) -> None:
        """Install DAOLib's main file from Nexus, like any mod."""
        if not self.nexus:
            self.open_url(daolib.MOD_URL)
            self.notify(
                f'No Nexus API token ({token_hint()}): use "Mod Manager Download" on the'
                " page that opened",
                markup=False,
            )
            return
        try:
            listing = await self.nexus.files(daolib.MOD_ID)
        except NexusError as exc:
            self.error(exc)
            return
        file_ids = default_files(listing.get("files", []))
        if not file_ids:
            self.open_url(f"{daolib.MOD_URL}?tab=files")
            self.notify("DAOLib's main file is not clear: choose it on the page that opened")
            return
        self.get_files(daolib.MOD_ID, file_ids)

    def wine_advice(self, targets: list[str] | None = None) -> daolib.WineAdvice | None:
        """What Proton or Wine lacks for the native DLLs of the enabled mods (or `targets`)."""
        if targets is None:
            targets = [
                target
                for entry, mod in self.library.ordered()
                if entry.enabled
                for target in self.library.targets(mod)
            ]
        needed = daolib.needed_overrides(targets)
        return daolib.wine_advice(needed, self.config.game_app_id, self.config.launch_command)

    def show_wine_advice(self, *, always: bool = False) -> None:
        """Explain the launch option the enabled native DLLs need; copy it to the clipboard."""
        advice = self.wine_advice()
        if advice is None:
            if always:
                self.notify("The launch options are set up for the native DLLs of your mods")
            return
        self.copy_to_clipboard(advice.suggestion)
        text = "\n".join([*advice.lines(), "", "The line is in the clipboard."])
        self.push_screen(TextScreen("Native DLLs under Proton", text))

    @work(exclusive=True, group="updates")
    async def check_for_update(self, manual: bool = False) -> None:
        """Ask PyPI for a newer dao-modman. At start only a newer version is reported;
        from the Tools menu every outcome is, and the update can be started right away."""
        current = updates.installed()
        if not updates.is_release(current):
            if manual:
                self.notify(f"dao-modman {current} runs from source: update it with git pull")
            return
        if manual:
            self.notify("Asking PyPI for the newest version ...", timeout=3)
        latest = await updates.latest()
        if latest is None:
            if manual:
                self.error("PyPI did not answer: is there an internet connection?")
            return
        if not updates.newer(latest, current):
            if manual:
                self.notify(f"dao-modman {current} is the newest version")
            return
        available = f"dao-modman {latest} is available (this is {current})"
        if not manual:
            self.notify(f"{available}: t → Check for a new version", timeout=15)
            return
        install = updates.install_kind()
        if install.command is None:
            text = f"{available}.\n\nUpdate it with:\n\n    {install.how}\n"
            self.push_screen(TextScreen("Update dao-modman", text))
            return
        question = (
            f"{available}.\n\nUpdate now? dao-modman closes, and the update runs in a new "
            f"window ({install.how}). Start dao-modman again when it is done."
        )
        if not await self.push_screen_wait(ConfirmScreen(question)):
            return
        try:
            updates.start_update(install.command)
        except (OSError, terminal.TerminalError) as exc:
            self.error(f"Cannot start the update: {exc}")
            return
        self.exit()

    def refresh_foreign(self) -> None:
        """Look for files in the mod directories that dao-modman does not manage."""
        user_dir = self.config.game_user_dir
        if not user_dir or not user_dir.is_dir():
            self.foreign = []
            return
        try:
            self.foreign = deploy.unmanaged(
                user_dir, self.config.dirs.deployed_file, self.config.game_install_dir
            )
        except (deploy.DeployError, addins.AddInsError, OSError) as exc:
            self.foreign = []
            self.error(exc)

    @work(exclusive=True, group="adopt")
    async def start_adopt(self) -> None:
        """Take the files we do not manage into the library, then offer to apply."""
        user_dir = self.config.game_user_dir
        if not user_dir or not user_dir.is_dir():
            self.error("Game user folder not found: set it in the settings (s)")
            return
        try:
            found = adopt.find(
                self.library, user_dir, self.config.dirs.deployed_file, self.config.game_install_dir
            )
        except (deploy.DeployError, addins.AddInsError, OSError) as exc:
            self.error(exc)
            return
        if not found.groups:
            self.notify("Every file in the mod directories is managed by dao-modman")
            return
        if not await self.push_screen_wait(ConfirmScreen(adopt.describe(found) + "\n\nAdopt?")):
            return
        try:
            result = await self.run_with_progress(
                "Adopting", adopt.adopt, self.library, user_dir, found
            )
        except (adopt.AdoptError, addins.AddInsError, OSError) as exc:
            self.error(exc)
            return
        finally:
            self.refresh_foreign()
            self.refresh_table()
        self.notify(f"Adopted {len(result.mods)} mod(s), {result.removed} file(s)", markup=False)
        message = (
            "The adopted files are now in the library, and no longer in the game.\n\n"
            "Apply now to install them again?"
        )
        if await self.push_screen_wait(ConfirmScreen(message)):
            self.action_apply()

    def choose_texture_size(self) -> None:
        """Set the longest side a deployed texture may have; kept in config.toml."""

        def done(choice: str | None) -> None:
            if choice is None or int(choice) == self.config.max_texture_size:
                return
            if self.config.config_file is None:
                self.error("No config file to save the setting in")
                return
            try:
                set_option(self.config.config_file, "max_texture_size", int(choice))
            except (OSError, ValueError) as exc:
                self.error(exc)
                return
            self.config.max_texture_size = int(choice)
            label = textures.LIMITS[int(choice)]
            self.notify(f"Texture size limit: {label}. Apply to put it into effect.")

        choices = [(str(size), label) for size, label in textures.LIMITS.items()]
        title = "Largest texture to deploy (larger ones are reduced at apply)"
        selected = str(self.config.max_texture_size)
        self.push_screen(ChoiceScreen(title, choices, selected=selected), done)

    @work
    async def show_chargen_report(self) -> None:
        """Show what the merged character creator list holds, and which entries are broken."""

        def build(progress: deploy.Progress) -> str:
            return report.chargen_report(self.config.game_install_dir, self.library, progress)[1]

        try:
            text = await self.run_with_progress("Checking the character creator list", build)
        except (pathops.PathOpError, OSError, ValueError) as exc:
            self.error(exc)
            return
        self.push_screen(TextScreen("Character creator list", text))

    def patch_laa(self) -> None:
        """Open the guide to getting a DRM-free executable, then install the one the user names."""
        install_dir = self.config.game_install_dir
        if not install_dir:
            self.error("Game install folder not found: set it in the settings (s)")
            return
        data_dir = self.config.dirs.data
        if laa.kept_exe(data_dir).is_file():
            try:
                laa.patch(install_dir, None, data_dir)
            except laa.LaaError as exc:
                self.error(exc)
            else:
                self.notify("LAA patch applied again from the saved copy")
            return

        def done(path: str | None) -> None:
            if not path:
                return
            try:
                backup, was_flagged = laa.patch(install_dir, Path(path), data_dir)
            except laa.LaaError as exc:
                self.error(exc)
                return
            how = "LAA flag set and patch applied" if was_flagged else "LAA patch applied"
            self.notify(
                f"{how}, original saved as {backup.name}; a copy is kept in the library and"
                " applied again on launch when Steam replaces it",
                markup=False,
            )

        self.open_url(laa.GUIDE_URL)
        title = (
            "Path of a DRM-free or LAA-patched DAOrigins.exe (the guide is open in your browser)"
        )
        self.push_screen(TextPromptScreen(title, placeholder="/path/to/DAOrigins.exe"), done)

    def run_tool(self, tool: str) -> None:
        install_dir = self.config.game_install_dir
        if not install_dir:
            self.error("Game install folder not found: set it in the settings (s)")
            return
        try:
            if tool == "laa_restore":
                laa.restore(install_dir, self.config.dirs.data)
                self.notify(
                    "Original game executable restored; launching leaves it alone until the"
                    " LAA patch is applied again"
                )
            elif tool == "console_enable":
                self.enable_console(install_dir)
            elif tool == "console_disable":
                console.disable(install_dir)
                self.notify("Developer console disabled")
        except (laa.LaaError, console.ConsoleError) as exc:
            self.error(exc)

    def enable_console(self, install_dir: Path) -> None:
        console.enable(install_dir)
        user_dir = self.config.game_user_dir
        key = console.ensure_key(user_dir) if user_dir else None
        self.notify(
            f"Developer console enabled, open it with: {console.key_label(key)}", markup=False
        )
        if console.fonts_installed(user_dir, self.library):
            return

        def done(confirmed: bool | None) -> None:
            if confirmed:
                self.open_url(console.FONTS_MOD_URL)

        self.push_screen(
            ConfirmScreen(
                "Without fonts.erf, what you type in the console stays invisible.\n\n"
                'Open the Nexus page of "Make CONSOLE commands visible" to install it?\n'
                'Use "Mod Manager Download" there and add the link with n.'
            ),
            done,
        )
