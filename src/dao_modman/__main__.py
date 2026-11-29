"""Command line entry point: the TUI by default, plus `nxm://` link handling."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from .core import (
    console,
    daolib,
    deploy,
    ipc,
    laa,
    nexus,
    nxm_handler,
    paths,
    report,
    terminal,
    windows,
)
from .core.config import (
    TOKEN_FILE,
    TOKEN_VAR,
    Config,
    ConfigError,
    load_config,
    load_token,
    token_warning,
)
from .core.library import Library
from .core.nexus import NexusError


def _report(message: str) -> None:
    """The handler has no terminal of its own, so errors also go to the desktop."""
    if sys.stderr:  # None under pythonw.exe
        print(f"error: {message}", file=sys.stderr)
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "--app-name=dao-modman", "dao-modman", message], check=False)
    else:
        windows.message_box("dao-modman", message)


def _forward(config: Config, url: str) -> bool:
    """Hand the link to the running instance, if there is one."""
    if config.runtime_dir is None or not ipc.is_running(config.runtime_dir):
        return False
    ipc.send_link(config.runtime_dir, url)
    return True


def cmd_nxm(url: str) -> int:
    """Pass a link to the running instance, or start one in a new terminal window."""
    config = load_config()
    try:
        nexus.parse_nxm(url)
        if not _forward(config, url):
            # python.exe on Windows: the handler itself runs windowless, under pythonw.exe
            argv = [windows.console_python(), "-m", "dao_modman", "--nxm", url]
            terminal.open_window(config.terminal, argv)
    except (NexusError, ipc.IpcError, terminal.TerminalError, OSError) as exc:
        _report(str(exc))
        return 1
    return 0


def cmd_nxm_uninstall() -> int:
    try:
        lines = nxm_handler.uninstall()
    except nxm_handler.HandlerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


def cmd_nxm_install() -> int:
    try:
        lines = nxm_handler.install()
    except nxm_handler.HandlerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    # The browser starts the handler: it rarely sees the variables set in a shell.
    config_dir = paths.config_dir()
    if not load_token(config_dir, environment=False):
        print(
            f"note: the handler may not find your API token: put it into "
            f"{config_dir / TOKEN_FILE} (or set {TOKEN_VAR} for your desktop session)"
        )
    if warning := token_warning(config_dir):
        print(f"warning: {warning}")
    return 0


def _library(config: Config) -> Library:
    return Library(config.dirs, config.ignore, unrar_command=config.unrar_command)


def cmd_laa(action: str, exe: Path | None) -> int:
    config = load_config()
    install_dir, data_dir = config.game_install_dir, config.dirs.data
    if not install_dir:
        print(
            "error: game install dir not found: set game_install_dir in config.toml",
            file=sys.stderr,
        )
        return 1
    try:
        if action == "patch":
            kept = laa.kept_exe(data_dir)
            if exe is None and not kept.is_file():
                print(
                    "error: pass a DRM-free or LAA-patched executable with --exe PATH; "
                    f"how to get one:\n  {laa.GUIDE_URL}",
                    file=sys.stderr,
                )
                return 1
            backup, was_flagged = laa.patch(install_dir, exe, data_dir)
            if was_flagged:
                print(f"set the LAA flag on the installed copy of {exe}")
            print(f"patched {laa.game_exe(install_dir)}\noriginal saved as {backup}")
            print(
                f"installed the saved copy {kept}" if exe is None else f"a copy is kept as {kept}"
            )
        elif action == "restore":
            print(f"restored {laa.restore(install_dir, data_dir)}")
            print("launching from dao-modman leaves it alone until the next 'laa patch'")
        else:
            print(f"{laa.game_exe(install_dir)}: {laa.status(install_dir)}")
    except laa.LaaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_console(action: str) -> int:
    config = load_config()
    if not config.game_install_dir:
        print(
            "error: game install dir not found: set game_install_dir in config.toml",
            file=sys.stderr,
        )
        return 1
    try:
        if action == "enable":
            console.enable(config.game_install_dir)
            key = console.ensure_key(config.game_user_dir) if config.game_user_dir else None
            print(f"console enabled, open it with: {console.key_label(key)}")
            if not console.fonts_installed(config.game_user_dir, _library(config)):
                print(f"console text is invisible without fonts.erf: {console.FONTS_MOD_URL}")
        elif action == "disable":
            console.disable(config.game_install_dir)
            print("console disabled")
        else:
            state = "enabled" if console.is_enabled(config.game_install_dir) else "disabled"
            print(f"console: {state}")
    except console.ConsoleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_conflicts() -> int:
    config = load_config()
    library = _library(config)
    user_dir = config.game_user_dir
    foreign = (
        deploy.unmanaged(user_dir, config.dirs.deployed_file, config.game_install_dir)
        if user_dir and user_dir.is_dir()
        else None
    )
    plan = deploy.build_plan(library, foreign)
    print(report.format_conflicts(library, plan) or "no conflicts")
    return 0


def cmd_daolib() -> int:
    config = load_config()
    library = _library(config)
    mod = library.daolib
    if mod is None:
        print(f"DAOLib: not installed ({daolib.MOD_URL}, or t → Install DAOLib in the TUI)")
    else:
        state = "enabled" if library.daolib_enabled() else "disabled"
        print(f"DAOLib {mod.version or '(version unknown)'}: installed, {state}")
    targets = [
        target
        for entry, other in library.ordered()
        if entry.enabled
        for target in library.targets(other)
    ]
    needed = daolib.needed_overrides(targets)
    if daolib.WINDOWS or not needed:
        return 0
    advice = daolib.wine_advice(needed, config.game_app_id, config.launch_command)
    if advice is None:
        print(f"Proton: {', '.join(f'{name}.dll' for name in needed)} set to load native")
        return 0
    print("\n".join(advice.lines()))
    return 1


def cmd_chargen() -> int:
    config = load_config()
    result, text = report.chargen_report(config.game_install_dir, _library(config))
    print(text)
    return 1 if result and result.dangling else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dao-modman", description=__doc__)
    commands = parser.add_subparsers(dest="command")
    parser.add_argument("--nxm", metavar="URL", help="start the TUI and download this link")
    nxm = commands.add_parser(
        "nxm", help="hand a 'Mod Manager Download' link to the TUI, or (un)register the handler"
    )
    nxm.add_argument("url", nargs="?")
    nxm_setup = nxm.add_mutually_exclusive_group()
    nxm_setup.add_argument(
        "--install-handler", action="store_true", help="register dao-modman for nxm:// links"
    )
    nxm_setup.add_argument("--uninstall-handler", action="store_true", help="unregister it again")
    laa_cmd = commands.add_parser("laa", help="Large Address Aware patch for the game exe")
    laa_cmd.add_argument("action", choices=["status", "patch", "restore"])
    laa_cmd.add_argument(
        "--exe", type=Path, help="DRM-free or LAA-patched executable to install (for patch)"
    )
    console_cmd = commands.add_parser("console", help="enable the game's developer console")
    console_cmd.add_argument("action", choices=["status", "enable", "disable"])
    commands.add_parser(
        "conflicts", help="report files that several mods ship, and whose copy is used"
    )
    commands.add_parser(
        "chargen", help="report on the merged character creator list and its broken entries"
    )
    commands.add_parser(
        "daolib", help="whether DAOLib is installed, and the launch option Proton needs for it"
    )
    args = parser.parse_args(argv)
    if args.command == "nxm":
        given = [args.url is not None, args.install_handler, args.uninstall_handler]
        if sum(given) != 1:
            nxm.error("give a link, --install-handler or --uninstall-handler (one of them)")
    try:
        return _run(args)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    if args.command == "nxm":
        if args.install_handler:
            return cmd_nxm_install()
        if args.uninstall_handler:
            return cmd_nxm_uninstall()
        return cmd_nxm(args.url)
    if args.command == "chargen":
        return cmd_chargen()
    if args.command == "conflicts":
        return cmd_conflicts()
    if args.command == "daolib":
        return cmd_daolib()
    if args.command == "console":
        return cmd_console(args.action)
    if args.command == "laa":
        return cmd_laa(args.action, args.exe)

    config = load_config()
    if args.nxm:
        # Lost the race against another instance that is starting: let that one handle it.
        try:
            if _forward(config, args.nxm):
                return 0
        except ipc.IpcError as exc:
            _report(str(exc))
            return 1

    from .tui.app import ModManApp

    ModManApp(config, links=[args.nxm] if args.nxm else []).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
