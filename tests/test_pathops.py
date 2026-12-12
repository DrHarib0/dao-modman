from __future__ import annotations

import pytest

from dao_modman.core.ignore import IgnoreRules
from dao_modman.core.models import Mod, PathOp
from dao_modman.core.pathops import (
    MIXED_PROBLEM,
    UNKNOWN_PROBLEM,
    PathOpError,
    dead_ops,
    default_mapping,
    game_layout,
    in_game_dir,
    kind,
    loose_root,
    matches,
    resolve,
    select,
)

MAPPING = {
    "override/mod/a.erf": "a.erf",
    "override/mod/docs/readme.txt": "docs/readme.txt",
    "override/mod/Optional/b.erf": "Optional/b.erf",
    "override/mod/Optional/sub/c.erf": "Optional/sub/c.erf",
}


def test_default_mapping_dazip_skips_non_contents() -> None:
    mod = Mod(id="m", name="M", kind="dazip")
    files = ["Manifest.xml", "contents/addins/m/x.gda", "readme.txt"]
    assert default_mapping(mod, files) == {"addins/m/x.gda": "contents/addins/m/x.gda"}


def test_default_mapping_with_several_dazips_and_loose_files() -> None:
    mod = Mod(id="m", name="M")
    files = [
        "readme.txt",
        "extra/tex.dds",
        "One.dazip/Manifest.xml",
        "One.dazip/Contents/addins/one/a.erf",
        "One.dazip/docs.txt",
        "sub/Two.dazip/manifest.xml",
        "sub/Two.dazip/contents/packages/core/data/two.erf",
        "NotADazip/Manifest.xml",  # no Contents folder next to it
    ]
    assert default_mapping(mod, files) == {
        "addins/one/a.erf": "One.dazip/Contents/addins/one/a.erf",
        "packages/core/data/two.erf": "sub/Two.dazip/contents/packages/core/data/two.erf",
        "packages/core/override/m/readme.txt": "readme.txt",
        "packages/core/override/m/extra/tex.dds": "extra/tex.dds",
        "packages/core/override/m/NotADazip/Manifest.xml": "NotADazip/Manifest.xml",
    }


def test_kind() -> None:
    ignored = IgnoreRules().matches
    dazip = ["X.dazip/Manifest.xml", "X.dazip/Contents/addins/x/a.erf"]
    assert kind(["a.erf", "docs/readme.txt"], ignored) == "override"
    assert kind(["Manifest.xml", "Contents/a.erf", "readme.txt"], ignored) == "dazip"
    assert kind([*dazip, "ReadMe.TXT", "manual.pdf", "docs/README"], ignored) == "dazip"
    assert kind([*dazip, "readme.txt", "textures/t.dds"], ignored) == "mixed"
    assert kind([*dazip, "X.dazip/extra.erf"], ignored) == "dazip"  # inside the dazip, not loose
    links = ["z - Manual.URL", "preview.JPG", "shots/1.png", "notes.docx", "page.html"]
    assert kind([*dazip, *links], ignored) == "dazip"
    assert kind([*dazip, "tex.dds"], ignored) == "mixed"  # textures are game files
    assert kind([*dazip, "chargenmorphcfg.xml"], ignored) == "mixed"
    assert kind([*dazip, "readme.txt"]) == "mixed"  # without rules, every loose file counts


@pytest.mark.parametrize(
    ("files", "root"),
    [
        (["Foo/a.erf", "Foo/sub/b.erf"], "Foo"),
        (["Foo-1.2/Foo/a.erf", "Foo-1.2/Foo/sub/b.erf"], "Foo-1.2/Foo"),  # nested: one root
        (["Foo/sub/a.erf"], "Foo/sub"),  # a single file: its folder
        (["a.erf", "Foo/b.erf"], ""),  # a file at the top: no wrapper
        (["Foo/a.erf", "Bar/b.erf"], ""),
        (["Foo/a.erf", "Foobar/b.erf"], ""),  # whole folder names only
        (["readme.txt", "Foo/a.erf"], "Foo"),  # ignored files do not count
        (["X.dazip/Manifest.xml", "X.dazip/Contents/addins/x/a.erf", "Foo/b.erf"], "Foo"),
        (["X.dazip/Manifest.xml", "X.dazip/Contents/addins/x/a.erf"], ""),  # no loose files
        (["readme.txt", "Foo/readme.txt", "Foo/a.erf"], ""),  # would get the same target
    ],
)
def test_loose_root(files: list[str], root: str) -> None:
    assert loose_root(files, IgnoreRules().matches) == root


def test_a_wrapper_folder_does_not_change_the_targets() -> None:
    mod = Mod(id="m", name="M")
    plain = default_mapping(mod, ["a.erf", "sub/b.erf"])
    wrapped = default_mapping(mod, ["Foo-1.2/Foo/a.erf", "Foo-1.2/Foo/sub/b.erf"])
    assert (
        list(plain)
        == list(wrapped)
        == [
            "packages/core/override/m/a.erf",
            "packages/core/override/m/sub/b.erf",
        ]
    )
    # an explicit root wins: files that are left out still go where they would
    assert default_mapping(mod, ["readme.txt", "Foo/a.erf"], root="Foo") == {
        "packages/core/override/m/a.erf": "Foo/a.erf",
        "packages/core/override/m/readme.txt": "readme.txt",
    }


def test_default_mapping_leaves_ignored_files_out() -> None:
    mod = Mod(id="m", name="M")
    files = ["a.erf", "readme.txt", "X.dazip/Manifest.xml", "X.dazip/Contents/addins/x/notes.txt"]
    files += ["X.dazip/Contents/addins/x/b.erf"]
    assert default_mapping(mod, files, IgnoreRules().matches) == {
        "packages/core/override/m/a.erf": "a.erf",
        "addins/x/b.erf": "X.dazip/Contents/addins/x/b.erf",
    }


def test_ignore_rules() -> None:
    rules = IgnoreRules(["*.TXT", "/top/", "docs/", "!docs/keep.erf", "*readme*"])
    for path in ("a.txt", "x/y/B.Txt", "top/a.erf", "x/docs/a.erf", "Docs/a.erf", "x/ReadMe_de"):
        assert rules.matches(path), path
    for path in ("a.erf", "x/top/a.erf", "docs.erf"):
        assert not rules.matches(path), path
    assert not IgnoreRules([]).matches("readme.txt")


def test_matches() -> None:
    assert matches("a/b", "a/b")
    assert matches("a/b", "A/B/c.txt")
    assert not matches("a/b", "a/bc")
    assert matches("*.txt", "readme.txt")
    assert matches("a/*/docs", "a/x/docs/readme.txt")
    assert not matches("*.txt", "a/b.erf")


def installed(ops: list[PathOp], ignored=None) -> list[str]:
    return list(select(MAPPING, ignored, ops)[0])


def test_exclude_file_and_directory_case_insensitive() -> None:
    ops = [PathOp("exclude", "override/mod/optional"), PathOp("exclude", "override/mod/a.erf")]
    chosen, left_out = select(MAPPING, None, ops)
    assert list(chosen) == ["override/mod/docs/readme.txt"]
    assert list(left_out) == [
        "override/mod/Optional/b.erf",
        "override/mod/Optional/sub/c.erf",
        "override/mod/a.erf",
    ]


def test_exclude_glob() -> None:
    assert installed([PathOp("exclude", "*/readme.txt"), PathOp("exclude", "*.erf")]) == []


def test_include_what_an_ignore_pattern_leaves_out() -> None:
    ignored = IgnoreRules().matches  # readme.txt is ignored by default
    assert "override/mod/docs/readme.txt" not in installed([], ignored)
    assert "override/mod/docs/readme.txt" in installed(
        [PathOp("include", "override/mod/docs/readme.txt")], ignored
    )


def test_ops_run_in_order() -> None:
    folder, file = "override/mod/Optional", "override/mod/Optional/sub/c.erf"
    # exclude a folder, include one file back
    ops = [PathOp("exclude", folder), PathOp("include", file)]
    assert installed(ops) == [file, "override/mod/a.erf", "override/mod/docs/readme.txt"]
    # reversed, the exclude wins again
    assert file not in installed(ops[::-1])


def test_dead_ops() -> None:
    live = [
        PathOp("exclude", "override/mod/a.erf"),
        PathOp("exclude", "override/MOD/optional"),  # a folder, without case
        PathOp("include", "override/mod/docs/readme.txt"),  # ignored files still count
        PathOp("exclude", "*.erf"),
    ]
    dead = [
        PathOp("exclude", "override/mod/gone.erf"),
        PathOp("exclude", "override/mod/Opt"),  # a prefix of a name is not a folder
        PathOp("exclude", "*.dds"),
    ]
    assert dead_ops(MAPPING, live + dead) == dead


def test_dead_ops_with_a_glob_that_is_also_a_literal_name() -> None:
    mapping = {"a/tex[1].dds": "1", "a/tex1.dds": "2"}
    assert dead_ops(mapping, [PathOp("exclude", "a/tex[1].dds")]) == []
    assert dead_ops({"a/tex1.dds": "2"}, [PathOp("exclude", "a/tex[1].dds")]) == []
    assert dead_ops({"a/tex2.dds": "2"}, [PathOp("exclude", "a/tex[1].dds")]) == [
        PathOp("exclude", "a/tex[1].dds")
    ]


def test_names_with_glob_characters_are_matched_literally() -> None:
    mapping = {"a/tex[1].dds": "1", "a/tex1.dds": "2"}
    assert select(mapping, None, [PathOp("exclude", "a/tex[1].dds")])[0] == {"a/tex1.dds": "2"}
    assert select(mapping, None, [PathOp("exclude", "a/*.dds")])[0] == {}  # a real glob


def test_input_mapping_is_not_mutated() -> None:
    before = dict(MAPPING)
    select(MAPPING, None, [PathOp("exclude", "override")])
    assert before == MAPPING


@pytest.mark.parametrize(
    "op",
    [PathOp("exclude", ".."), PathOp("include", "/abs/../.."), PathOp("remove", "a"),
     PathOp("rename", "a")],
)  # fmt: skip
def test_invalid_ops(op: PathOp) -> None:
    with pytest.raises(PathOpError):
        select(MAPPING, None, [op])


def test_resolve_uses_mod_ops() -> None:
    mod = Mod(id="m", name="M", ops=[PathOp("exclude", "packages/core/override/m/docs")])
    assert resolve(mod, ["a.erf", "docs/x.erf"]) == {"packages/core/override/m/a.erf": "a.erf"}
    # the ignore patterns leave the readme out, an include brings it back
    mod.ops = [PathOp("include", "packages/core/override/m/readme.txt")]
    assert resolve(mod, ["a.erf", "readme.txt"], IgnoreRules().matches) == {
        "packages/core/override/m/a.erf": "a.erf",
        "packages/core/override/m/readme.txt": "readme.txt",
    }


# -- game-folder mods: layouts taken from real DAOLib plugins and other bin_ship mods -------

DAOLIB = [
    "README.txt",
    "bin_ship/daolib/addresses/daoaddresses-4eb19d53-009ec0a2-004e3024-00400000.bin",
    "bin_ship/daolib/addresses/daoaddresses-code.index",
    "bin_ship/dinput8.dll",
    "bin_ship/dinput8.pdb",
]


def _targets(files: list[str]) -> dict[str, str]:
    return default_mapping(Mod(id="m", name="M"), files, IgnoreRules().matches)


def test_daolib_itself_goes_to_bin_ship() -> None:
    assert _targets(DAOLIB) == {rel: rel for rel in DAOLIB[1:]}
    assert kind(DAOLIB, IgnoreRules().matches) == "daolib"


def test_plugin_with_bin_ship_folder_and_extras_at_the_top() -> None:
    files = [  # Full Detail LOD's DAOLib plugin
        "LICENSE.txt",
        "README.txt",
        "bin_ship/daolib/plugins/FullDetailLOD/FullDetailLOD.dll",
        "bin_ship/daolib/plugins/FullDetailLOD/FullDetailLOD.ini",
        "source/FullDetailLOD.cpp",
    ]
    assert list(_targets(files)) == files[2:4]
    assert kind(files, IgnoreRules().matches) == "plugin"


def test_plugin_with_override_folder_is_not_mixed() -> None:
    files = [  # DAO Turn Based: its override/ belongs to the plugin
        "bin_ship/daolib/plugins/turnbased/turnbased.dll",
        "bin_ship/daolib/plugins/turnbased/override/tb_gld.mmh",
        "bin_ship/daolib/plugins/turnbased/override/vfx_base_turnbased.gda",
    ]
    assert list(_targets(files)) == files
    assert kind(files) == "plugin"


def test_bin_ship_below_a_wrapper_folder() -> None:
    top = "DAO_PS5_Controller_and_HUD_Scale_v1.0.0"
    files = [
        f"{top}/README.txt",
        f"{top}/bin_ship/daolib/plugins/daogp_hudscale/daogp_hudscale.dll",
        f"{top}/bin_ship/xinput1_3.dll",
    ]
    assert _targets(files) == {
        "bin_ship/daolib/plugins/daogp_hudscale/daogp_hudscale.dll": files[1],
        "bin_ship/xinput1_3.dll": files[2],
    }


def test_bare_plugin_folders_go_to_the_plugins_folder() -> None:
    files = [  # Party Size Expansion: two plugins, one with data in a subfolder
        "partyhud/partyhud.dll",
        "pickerslots/pickerslots.dll",
        "pickerslots/stagefix2/teagan_chantry.stg",
    ]
    assert _targets(files) == {
        "bin_ship/daolib/plugins/partyhud/partyhud.dll": files[0],
        "bin_ship/daolib/plugins/pickerslots/pickerslots.dll": files[1],
        "bin_ship/daolib/plugins/pickerslots/stagefix2/teagan_chantry.stg": files[2],
    }
    assert kind(files) == "plugin"


def test_plugin_folder_below_a_wrapper_or_plugins_folder() -> None:
    quicksaves = [  # extras beside the plugin folder stay out
        "DAOQuicksaves/LICENSE",
        "DAOQuicksaves/README.md",
        "DAOQuicksaves/daoquicksaves/daoquicksaves.dll",
    ]
    assert list(_targets(quicksaves)) == ["bin_ship/daolib/plugins/daoquicksaves/daoquicksaves.dll"]
    assert list(_targets(["plugins/debuglog/debuglog.dll"])) == [
        "bin_ship/daolib/plugins/debuglog/debuglog.dll"
    ]


def test_asi_mod_goes_to_bin_ship() -> None:
    files = ["DAFix.asi", "DAFix.ini", "dinput8.dll"]
    assert list(_targets(files)) == [f"bin_ship/{rel}" for rel in files]


@pytest.mark.parametrize(
    "files",
    [
        # DA2 Combat: a plugin, and override files for the user dir
        ["combatpace/combatpace.dll", "DA2Combat/bow.anb", "DA2Combat/anim_da2combat.gda"],
        # Improves with level up: plugins and a dazip (unpacked on import)
        [
            "plugins/itemmaterial/itemmaterial.dll",
            "dao_itms_evlv.dazip/Manifest.xml",
            "dao_itms_evlv.dazip/Contents/addins/x/a.erf",
        ],
        # Extended Variations: one folder for the game, one for the user dir
        [
            "GameFiles/bin_ship/daolib/plugins/ev/ev.dll",
            "DocumentsFiles/packages/core/override/Extended_Variations/var_item.gda",
        ],
        # DAOCoop: the layout of the install dir, packages/ included
        ["bin_ship/dinput8.dll", "DAOCoop/dxvk/d3d9.dll", "packages/core/override/c/x.gfx"],
    ],
)
def test_mixed_game_folder_mods_install_nothing(files: list[str]) -> None:
    assert game_layout(files).problem == MIXED_PROBLEM
    assert _targets(files) == {}
    assert kind(files) == "mixed"


def test_dlls_in_an_unknown_layout_install_nothing() -> None:
    files = ["Auto Run 1.0.1/Copy into bin_ship/version.dll", "Auto Run 1.0.1/README.txt"]
    assert game_layout(files, IgnoreRules().matches).problem == UNKNOWN_PROBLEM
    assert _targets(files) == {}


def test_in_game_dir() -> None:
    assert in_game_dir("bin_ship/dinput8.dll")
    assert in_game_dir("Bin_Ship/daolib/plugins/x/x.dll")
    assert not in_game_dir("packages/core/override/m/bin_ship.txt")
