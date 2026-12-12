"""Resolve a mod's target paths: the default mapping, then which files are installed.

The ignore patterns leave some files out; the user's exclude and include operations decide
about the rest. Where files go is fixed: the game finds override files by name.

Targets are relative to the game user dir, except those below `bin_ship/`: those belong in
the game's install dir (the user dir has no such folder), see `in_game_dir`.
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from . import dazip, overridepkg
from .models import (
    KIND_DAOLIB,
    KIND_DAZIP,
    KIND_MIXED,
    KIND_OVERRIDE,
    KIND_PACKAGE,
    KIND_PLUGIN,
    OP_EXCLUDE,
    OP_INCLUDE,
    Mod,
    PathOp,
)
from .paths import normalize_rel

OVERRIDE_DIR = "packages/core/override"
GAME_DIR = "bin_ship"  # the game's program folder, in its install dir
PLUGINS_DIR = f"{GAME_DIR}/daolib/plugins"  # where DAOLib loads its plugins from
DAOLIB_ADDRESSES = f"{GAME_DIR}/daolib/addresses"  # shipped by DAOLib itself
_GLOB_CHARS = frozenset("*?[")
_NATIVE_SUFFIXES = (".dll", ".asi")
# Files the game reads as resources: found outside a game-folder mod's root, they are meant
# for the user dir, which such a mod cannot install yet.
_RESOURCE_SUFFIXES = (
    *(".erf", ".rim", ".gda", ".tlk", ".ncs", ".nss", ".dlg", ".cut", ".cub", ".stg", ".plo"),
    *(".uti", ".utc", ".utp", ".utm", ".are", ".lvl", ".mor", ".mop", ".fxe", ".gfx", ".swf"),
    *(".dds", ".tga", ".mmh", ".msh", ".mao", ".phy", ".anb", ".ani", ".evt", ".gad"),
)
_CONTENT_DIRS = frozenset({"packages", "override", "addins", "modules"})
MIXED_PROBLEM = "mixes game-folder files with files for the user folder: not supported yet"
UNKNOWN_PROBLEM = "has DLL or ASI files in an unknown layout (not below bin_ship): not installed"


class PathOpError(Exception):
    pass


# Tells whether a file (by its path inside the mod) is ignored, i.e. never deployed.
Ignored = Callable[[str], bool]


def package_roots(files: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """`(dazip roots, override package roots)`: folder -> path of its Manifest.xml."""
    dazips = dazip.roots(files)
    packages = {
        folder: manifest
        for folder, manifest in overridepkg.roots(files).items()
        if folder not in dazips
    }
    return dazips, packages


def in_game_dir(target: str) -> bool:
    """True for a target below the game's install dir (`bin_ship/...`), not the user dir."""
    return target.partition("/")[0].casefold() == GAME_DIR


@dataclass
class GameLayout:
    """Where a mod's game-folder files are: archive folder -> target folder.

    `roots` is empty for a mod without game-folder files. `problem` says why nothing of the
    mod is installed: it also has files for the user dir, or DLLs where no rule places them.
    """

    roots: dict[str, str] = field(default_factory=dict)
    problem: str | None = None


def _folders(rel: str) -> list[str]:
    """The folders that hold `rel`, outermost first (without the top level "")."""
    parts = rel.split("/")[:-1]
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


def _depth(folder: str) -> int:
    return folder.count("/") + 1 if folder else 0


def _game_roots(files: list[str]) -> dict[str, str]:
    """Archive folder -> target folder, by the first rule that applies.

    1. The shallowest folder named `bin_ship`: the archive holds the game's folder layout.
    2. Plugin folders, `F/F.dll` (DAOLib's naming rule), the shallowest ones sharing their
       parent: each goes to `bin_ship/daolib/plugins/F`.
    3. The shallowest folder holding `*.asi` files: an ASI loader's mods go into `bin_ship`.
    """
    bin_ship = [f for rel in files for f in _folders(rel) if f.rpartition("/")[2] == GAME_DIR]
    if bin_ship:
        return {min(bin_ship, key=lambda f: (_depth(f), f)): GAME_DIR}
    plugins = sorted(
        {
            folder
            for rel in files
            if (folder := posixpath.dirname(rel))
            and posixpath.basename(rel) == posixpath.basename(folder) + ".dll"
        },
        key=lambda f: (_depth(f), f),
    )
    if plugins:
        parent = posixpath.dirname(plugins[0])
        return {
            folder: f"{PLUGINS_DIR}/{posixpath.basename(folder)}"
            for folder in plugins
            if posixpath.dirname(folder) == parent
        }
    asi = [posixpath.dirname(rel) for rel in files if rel.endswith(".asi")]
    if asi:
        return {min(asi, key=lambda f: (_depth(f), f)): GAME_DIR}
    return {}


def _owner(roots: dict[str, str], rel: str) -> str | None:
    """The root folder that holds `rel`, if any."""
    return dazip.owner(dict.fromkeys(roots, ""), rel)


def _for_user_dir(folded: str) -> bool:
    """Whether a file outside a game-folder root is content for the user dir, not an extra."""
    if folded.endswith((*_RESOURCE_SUFFIXES, *_NATIVE_SUFFIXES)):
        return True
    return any(part in _CONTENT_DIRS for part in folded.split("/")[:-1])


def game_layout(files: list[str], ignored: Ignored | None = None) -> GameLayout:
    """Find a mod's game-folder files (see `_game_roots`), and whether it can be installed.

    Folder names are compared without case. Files outside the roots are extras (licenses,
    sources) that are not installed, unless they are game content for the user dir: then
    the mod is mixed and nothing is installed. Neither is a mod whose DLLs no rule places.
    """
    used = [rel for rel in files if not (ignored and ignored(rel))]
    folded = {rel.casefold(): rel for rel in used}
    dazips, packages = package_roots(used)
    roots = _game_roots(list(folded))
    if not roots:
        loose = [f for f, rel in folded.items() if dazip.owner({**dazips, **packages}, rel) is None]
        if any(f.endswith(_NATIVE_SUFFIXES) for f in loose):
            return GameLayout(problem=UNKNOWN_PROBLEM)
        return GameLayout()
    # the archive's spelling of each root folder
    spelled = {}
    for f, rel in folded.items():
        root = _owner(roots, f)
        if root is not None and root not in spelled:
            spelled[root] = rel[: len(root)]
    layout = GameLayout({spelled.get(root, root): target for root, target in roots.items()})
    outside = [f for f in folded if _owner(roots, f) is None]
    if dazips or packages or any(_for_user_dir(f) for f in outside):
        layout.problem = MIXED_PROBLEM
    return layout


def loose_root(files: list[str], ignored: Ignored | None = None) -> str:
    """The folder that holds all loose override files of a mod: a wrapper, or "" for none.

    Only files outside every dazip and override package count, and no ignored ones, so a
    readme next to the wrapper does not keep it. Nested wrappers are one root (`A/B`). An
    ignored file outside the root keeps its path, so the root is "" if such a file would
    get the same target as one from inside it.
    """
    dazips, packages = package_roots(files)
    roots = {**dazips, **packages}
    loose = [rel for rel in files if dazip.owner(roots, rel) is None]
    counted = [rel for rel in loose if not (ignored and ignored(rel))]
    if not counted:
        return ""
    common = posixpath.dirname(counted[0]).split("/")
    for rel in counted[1:]:
        parts = posixpath.dirname(rel).split("/")
        while parts[: len(common)] != common:
            common.pop()
    root = "/".join(common)
    if root:
        inside = {rel[len(root) + 1 :].casefold() for rel in loose if rel.startswith(root + "/")}
        if any(rel.casefold() in inside for rel in loose if not rel.startswith(root + "/")):
            return ""
    return root


def default_mapping(
    mod: Mod, files: list[str], ignored: Ignored | None = None, *, root: str | None = None
) -> dict[str, str]:
    """Map target path (relative to the game user dir) -> file inside `mods/<id>/files/`.

    Files of a dazip go where its `Contents/` folder says, files of an override package
    where its `BioWare/Dragon Age/` folder says; whatever else is in such a package
    (Manifest.xml, extras) is not installed. Files outside any package are loose override
    files: they go to the mod's own override folder without their wrapper folder `root`
    (default: `loose_root` by `ignored`), so a version that adds or drops one installs to
    the same place. Ignored files are left out altogether.

    A mod with game-folder files (see `game_layout`) installs those below `bin_ship/` and
    nothing else, or nothing at all if it has a problem.
    """
    layout = game_layout(files, ignored)
    if layout.problem:
        return {}
    if layout.roots:
        mapping = {}
        for rel in files:
            if ignored is not None and ignored(rel):
                continue
            root = _owner(layout.roots, rel)
            if root is not None:
                mapping[f"{layout.roots[root]}/{rel[len(root) + 1 if root else 0 :]}"] = rel
        return mapping
    dazips, packages = package_roots(files)
    roots = {**dazips, **packages}
    wrapper = loose_root(files, ignored) if root is None else root
    mapping: dict[str, str] = {}
    for rel in files:
        if ignored is not None and ignored(rel):
            continue
        owner = dazip.owner(roots, rel)
        if owner is None:
            inner = rel[len(wrapper) + 1 :] if wrapper and rel.startswith(wrapper + "/") else rel
            mapping[f"{OVERRIDE_DIR}/{mod.id}/{inner}"] = rel
        elif owner in packages:
            if target := overridepkg.target(owner, rel):
                mapping[target] = rel
        else:
            head, _, rest = rel[len(owner) + 1 if owner else 0 :].partition("/")
            if head.casefold() == dazip.CONTENTS and rest:
                mapping[rest] = rel
    return mapping


def kind(files: list[str], ignored: Ignored | None = None) -> str:
    """What a mod consists of: dazip(s), override package(s), loose override files, files
    for the game folder (DAOLib itself, or plugins), or a mix.

    Ignored files do not count as loose files: a dazip shipped with a readme is still a dazip.
    """
    layout = game_layout(files, ignored)
    if layout.problem:
        return KIND_MIXED
    if layout.roots:
        targets = default_mapping(Mod(id="", name=""), files, ignored)
        daolib = any(t.casefold().startswith(DAOLIB_ADDRESSES + "/") for t in targets)
        return KIND_DAOLIB if daolib else KIND_PLUGIN
    dazips, packages = package_roots(files)
    roots = {**dazips, **packages}
    loose = any(dazip.owner(roots, rel) is None and not (ignored and ignored(rel)) for rel in files)
    kinds = [
        kind
        for kind, present in (
            (KIND_DAZIP, bool(dazips)),
            (KIND_PACKAGE, bool(packages)),
            (KIND_OVERRIDE, loose or not roots),
        )
        if present
    ]
    return kinds[0] if len(kinds) == 1 else KIND_MIXED


def _is_glob(pattern: str) -> bool:
    return any(char in _GLOB_CHARS for char in pattern)


def _prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


def matches(pattern: str, path: str, *, glob: bool = True) -> bool:
    """True if `pattern` names `path` or one of its parent directories (case-insensitive)."""
    pattern, path = pattern.casefold(), path.casefold()
    wanted = pattern.split("/")
    if path.split("/")[: len(wanted)] == wanted:
        return True
    return glob and _is_glob(pattern) and any(fnmatchcase(p, pattern) for p in _prefixes(path))


def validate(op: PathOp) -> PathOp:
    """Return a normalized copy of `op`, raising PathOpError if it is unusable."""
    if op.op not in (OP_EXCLUDE, OP_INCLUDE):
        raise PathOpError(f"unknown operation {op.op!r}")
    try:
        return PathOp(op.op, normalize_rel(op.path))
    except ValueError as exc:
        raise PathOpError(f"{op.describe()}: {exc}") from exc


def _named(op: PathOp, targets: Iterable[str]) -> list[str]:
    """The targets an operation names. A glob only counts as one when it is not also the
    literal path of a file or folder."""
    targets = list(targets)
    glob = not any(matches(op.path, target, glob=False) for target in targets)
    return [target for target in targets if matches(op.path, target, glob=glob)]


def dead_ops(targets: Iterable[str], ops: list[PathOp]) -> list[PathOp]:
    """The operations that name none of `targets`, e.g. after an update moved the files."""
    targets = list(targets)
    return [op for op in ops if not _named(validate(op), targets)]


def select[T](
    mapping: dict[str, T], ignored: Callable[[T], bool] | None, ops: list[PathOp]
) -> tuple[dict[str, T], dict[str, T]]:
    """Split a target -> source mapping into `(installed, left out)`.

    A file starts out installed unless `ignored` (the ignore patterns) says otherwise; then
    each operation, in order, excludes or includes the files it names. A glob only counts as
    one when it is not also the literal path of a file or folder.
    """
    installed = {t: not (ignored and ignored(source)) for t, source in mapping.items()}
    for op in map(validate, ops):
        for target in _named(op, mapping):
            installed[target] = op.op == OP_INCLUDE
    chosen = {t: source for t, source in sorted(mapping.items()) if installed[t]}
    left_out = {t: source for t, source in sorted(mapping.items()) if not installed[t]}
    return chosen, left_out


def resolve(mod: Mod, files: list[str], ignored: Ignored | None = None) -> dict[str, str]:
    """Final target -> source mapping for a mod: what gets installed."""
    return select(default_mapping(mod, files), ignored, mod.ops)[0]
