from __future__ import annotations

from pathlib import Path

import pytest

from dao_modman.core import daolib, deploy
from dao_modman.core.library import Library
from dao_modman.core.models import Mod, NexusInfo

from .conftest import make_zip

DAOLIB_FILES = {"bin_ship/dinput8.dll": "loader", "bin_ship/daolib/addresses/a.bin": "addr"}

LOCALCONFIG = """"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"18000"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"other %command%"
\t\t\t\t\t}
\t\t\t\t\t"47810"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1"
\t\t\t\t\t\t"LaunchOptions"\t\t"%s"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""


def steam_root(tmp_path: Path, *options: str) -> Path:
    root = tmp_path / "Steam"
    for index, line in enumerate(options):
        config = root / f"userdata/{index + 1}/config/localconfig.vdf"
        config.parent.mkdir(parents=True)
        config.write_text(LOCALCONFIG.replace("%s", line.replace('"', '\\"'), 1))
    return root


def test_library_knows_daolib(tmp_path: Path, library: Library) -> None:
    assert library.daolib is None and not library.daolib_enabled()
    mod = library.import_archive(make_zip(tmp_path / "DAOLib.zip", DAOLIB_FILES))
    assert library.daolib is mod and library.daolib_enabled()
    library.profile.entry(mod.id).enabled = False
    assert not library.daolib_enabled()
    by_id = Mod(id="x", name="X", nexus=NexusInfo("dragonage", daolib.MOD_ID, 1))
    assert daolib.is_daolib(by_id)


def test_plugin_without_daolib_is_warned_about(tmp_path: Path, library: Library) -> None:
    library.import_archive(make_zip(tmp_path / "QT.zip", {"questtracker/questtracker.dll": "q"}))
    asi = {"DAFix.asi": "a", "DAFix.ini": "i"}  # brings its own loader: no warning
    library.import_archive(make_zip(tmp_path / "DAFix.zip", asi))
    assert deploy.build_plan(library).warnings == [
        "QT is a DAOLib plugin, but DAOLib is not installed (t → Install DAOLib)"
    ]
    mod = library.import_archive(make_zip(tmp_path / "DAOLib.zip", DAOLIB_FILES))
    assert deploy.build_plan(library).warnings == []
    library.profile.entry(mod.id).enabled = False
    assert deploy.build_plan(library).warnings == [
        "QT is a DAOLib plugin, but DAOLib is not enabled"
    ]


def test_needed_overrides() -> None:
    targets = [
        "bin_ship/dinput8.dll",
        "bin_ship/XInput1_3.dll",
        "bin_ship/DAOModBase.ini",
        "bin_ship/daolib/plugins/version/version.dll",  # loaded by path: no override needed
        "bin_ship/mymod.dll",  # not a system DLL
    ]
    assert daolib.needed_overrides(targets) == ["dinput8", "xinput1_3"]


def test_launch_options(tmp_path: Path) -> None:
    root = steam_root(tmp_path, "PROTON_LOG=1 prime-run %command%", "")
    assert daolib.launch_options("47810", [root]) == ["PROTON_LOG=1 prime-run %command%", ""]
    assert daolib.launch_options("12345", [root]) == []


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ("", 'WINEDLLOVERRIDES="dinput8=n,b" %command%'),
        ("prime-run %command%.", 'WINEDLLOVERRIDES="dinput8=n,b" prime-run %command%.'),
        (
            "-enabledeveloperconsole",
            'WINEDLLOVERRIDES="dinput8=n,b" %command% -enabledeveloperconsole',
        ),
        (
            'WINEDLLOVERRIDES="d3d9=n" %command%',
            'WINEDLLOVERRIDES="d3d9=n;dinput8=n,b" %command%',
        ),
        ('WINEDLLOVERRIDES="dinput8=n,b" %command%', 'WINEDLLOVERRIDES="dinput8=n,b" %command%'),
        (
            "WINEDLLOVERRIDES=dinput8,xinput1_3=native %command%",
            "WINEDLLOVERRIDES=dinput8,xinput1_3=native %command%",
        ),
    ],
)
def test_suggested(options: str, expected: str) -> None:
    assert daolib.suggested(options, ["dinput8"]) == expected


def test_disabled_override_does_not_count() -> None:
    assert daolib.native_in('WINEDLLOVERRIDES="dinput8=b;d3d9=" %command%') == set()


def test_wine_advice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daolib, "WINDOWS", False)
    root = steam_root(tmp_path, "prime-run %command%")
    advice = daolib.wine_advice(["dinput8", "d3d9"], "47810", roots=[root])
    assert advice is not None
    assert advice.missing == ["dinput8", "d3d9"] and advice.replaces_dxvk
    assert advice.suggestion == 'WINEDLLOVERRIDES="dinput8,d3d9=n,b" prime-run %command%'
    assert "Steam launch options" in "\n".join(advice.lines())

    done = steam_root(tmp_path / "set", 'WINEDLLOVERRIDES="dinput8=n,b" %command%')
    assert daolib.wine_advice(["dinput8"], "47810", roots=[done]) is None
    assert daolib.wine_advice([], "47810", roots=[root]) is None

    command = ["lutris", "lutris:rungame/dao"]
    advice = daolib.wine_advice(["dinput8"], None, command)
    assert advice is not None and advice.command
    assert advice.suggestion == 'env WINEDLLOVERRIDES="dinput8=n,b" lutris lutris:rungame/dao'
    assert (
        daolib.wine_advice(["dinput8"], None, ["env", "WINEDLLOVERRIDES=dinput8=n", *command])
        is None
    )

    monkeypatch.setattr(daolib, "WINDOWS", True)
    assert daolib.wine_advice(["dinput8"], "47810", roots=[root]) is None
