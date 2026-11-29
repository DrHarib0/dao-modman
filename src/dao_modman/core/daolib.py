"""DAOLib, the loader of native plugins, and running native DLL mods under Proton or Wine.

DAOLib (https://www.nexusmods.com/dragonage/mods/7052) is `bin_ship/dinput8.dll` plus
address files in `bin_ship/daolib/addresses/`; its plugins live in
`bin_ship/daolib/plugins/<name>/`. It is a mod like any other in the library, and dao-modman
knows about it: a tool installs it, plugins without it get a warning.

The game loads such DLLs from `bin_ship` in place of system ones. Wine prefers its own
built-in copy of a system DLL, so under Proton it needs `WINEDLLOVERRIDES`, set in the game's
Steam launch options. dao-modman reads them (never writes: Steam rewrites its config while
it runs) and suggests the line to use.
"""

from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import pathops, paths
from .models import KIND_DAOLIB, Mod

WINDOWS = sys.platform == "win32"

MOD_ID = 7052
MOD_URL = f"https://www.nexusmods.com/dragonage/mods/{MOD_ID}"
OVERRIDES_VAR = "WINEDLLOVERRIDES"

# System DLLs that Wine has a built-in copy of, and that game mods ship to be loaded instead:
# without an override, Wine ignores the mod's copy in bin_ship.
WINE_BUILTINS = frozenset(
    {
        *("dinput8", "dinput", "d3d9", "d3d8", "d3d11", "dxgi", "d3dx9_36", "d3dx9_43"),
        *("version", "winmm", "dsound", "xinput1_3", "xinput1_4", "xinput9_1_0", "winhttp"),
    }
)
# Proton's own d3d9.dll is DXVK: a mod's d3d9.dll replaces it
DXVK_DLL = "d3d9"


def is_daolib(mod: Mod) -> bool:
    return mod.kind == KIND_DAOLIB or bool(mod.nexus and mod.nexus.mod_id == MOD_ID)


def needs_daolib(targets: Iterable[str]) -> bool:
    """Whether a mod's targets include a DAOLib plugin."""
    prefix = pathops.PLUGINS_DIR.casefold() + "/"
    return any(target.casefold().startswith(prefix) for target in targets)


def needed_overrides(targets: Iterable[str]) -> list[str]:
    """The DLLs in bin_ship itself that Wine only loads with an override, by name."""
    names = set()
    for target in targets:
        folder, _, name = target.casefold().rpartition("/")
        stem, dot, suffix = name.rpartition(".")
        if folder == pathops.GAME_DIR and dot and suffix == "dll" and stem in WINE_BUILTINS:
            names.add(stem)
    return sorted(names)


# -- Steam launch options -------------------------------------------------------------

_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def _parse_vdf(text: str) -> dict:
    """Valve's KeyValues text format: nested `"key" "value"` and `"key" { ... }`."""
    root: dict = {}
    stack = [root]
    key: str | None = None
    for match in _VDF_TOKEN.finditer(text):
        quoted, brace = match.groups()
        if brace == "{":
            child: dict = {}
            stack[-1][key or ""] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = quoted
        else:
            stack[-1][key] = re.sub(r"\\(.)", r"\1", quoted)
            key = None
    return root


def _find(tree: dict, *keys: str) -> object:
    """Look up nested keys without case, as Steam does."""
    node: object = tree
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = next((v for k, v in node.items() if k.casefold() == key.casefold()), None)
    return node


def launch_options(app_id: str, roots: list[Path] | None = None) -> list[str]:
    """The game's Steam launch options of each Steam account on this computer ("" if none)."""
    found = []
    for root in paths.steam_roots() if roots is None else roots:
        for config in sorted(root.glob("userdata/*/config/localconfig.vdf")):
            try:
                tree = _parse_vdf(config.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            app = _find(tree, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps", app_id)
            if isinstance(app, dict):
                options = _find(app, "LaunchOptions")
                found.append(options if isinstance(options, str) else "")
    return found


_ASSIGNMENT = re.compile(rf'(?:^|\s){OVERRIDES_VAR}=("[^"]*"|\'[^\']*\'|\S*)')


def _native(value: str) -> set[str]:
    """The DLLs a WINEDLLOVERRIDES value loads native first: `a,b=n,b;c=n`."""
    names = set()
    for entry in value.strip("\"'").split(";"):
        dlls, _, mode = entry.partition("=")
        if mode.strip().casefold().startswith("n"):
            names.update(dll.strip().casefold() for dll in dlls.split(",") if dll.strip())
    return names


def native_in(options: str) -> set[str]:
    """The DLLs a launch options line (or a joined command) sets to load native first."""
    return {name for value in _ASSIGNMENT.findall(options) for name in _native(value)}


def suggested(options: str, needed: list[str]) -> str:
    """`options` with the missing overrides added; the rest of the line stays as it is."""
    missing = [name for name in needed if name not in native_in(options)]
    if not missing:
        return options
    entry = f"{','.join(missing)}=n,b"
    match = _ASSIGNMENT.search(options)
    if match:  # add to the variable that is there
        value = match.group(1).strip("\"'")
        merged = f'{OVERRIDES_VAR}="{value};{entry}"' if value else f'{OVERRIDES_VAR}="{entry}"'
        start = match.start(1) - len(OVERRIDES_VAR) - 1
        return options[:start] + merged + options[match.end(1) :]
    variable = f'{OVERRIDES_VAR}="{entry}"'
    if not options.strip():
        return f"{variable} %command%"
    if "%command%" not in options:  # Steam passes such options to the game as arguments
        return f"{variable} %command% {options.strip()}"
    return f"{variable} {options.strip()}"


@dataclass
class WineAdvice:
    """What the launch setup lacks for the native DLLs a plan deploys."""

    missing: list[str]  # DLL names without a native override
    current: str | None  # the launch options (or command) they were looked for in
    suggestion: str  # the line to use instead
    command: bool  # a configured launch_command, not Steam's launch options
    replaces_dxvk: bool  # a mod's d3d9.dll takes the place of Proton's DXVK

    def lines(self) -> list[str]:
        names = ", ".join(f"{name}.dll" for name in self.missing)
        where = (
            "your launch_command in config.toml"
            if self.command
            else "the game's Steam launch options (Steam → Dragon Age → Properties → General)"
        )
        text = [
            f"Wine uses its own {names} and ignores the mod's copy in bin_ship, unless told",
            f"otherwise. Set this in {where}:",
            "",
            f"  {self.suggestion}",
        ]
        if self.current:
            text += ["", f"Now: {self.current}"]
        if self.replaces_dxvk:
            text += ["", "A mod's d3d9.dll replaces Proton's DXVK: expect lower performance."]
        return text


def wine_advice(
    needed: list[str],
    app_id: str | None,
    launch_command: list[str] | None = None,
    roots: list[Path] | None = None,
) -> WineAdvice | None:
    """What to change so that Wine loads the `needed` DLLs, or None if nothing (or Windows).

    With several Steam accounts, the options of one that has them all set count.
    """
    if WINDOWS or not needed:
        return None
    dxvk = DXVK_DLL in needed
    if launch_command:
        current = shlex.join(launch_command)
        missing = [name for name in needed if name not in native_in(current)]
        if not missing:
            return None
        variable = f'{OVERRIDES_VAR}="{",".join(missing)}=n,b"'
        return WineAdvice(missing, current, f"env {variable} {current}", True, dxvk)
    options = launch_options(app_id, roots) if app_id else []
    if any(not [n for n in needed if n not in native_in(line)] for line in options):
        return None
    current = next((line for line in options if line), "")
    missing = [name for name in needed if name not in native_in(current)]
    return WineAdvice(missing, current or None, suggested(current, needed), False, dxvk)
