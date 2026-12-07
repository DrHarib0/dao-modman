#!/usr/bin/env bash
# Move the dao-modman library and the Dragon Age: Origins saves between computers or
# operating systems (e.g. CachyOS and Windows on a dual boot), through a .zip file.
#
#   dao-modman-transfer.sh export [FILE.zip]   # default: ~/dao-modman-transfer-<date>.zip
#   dao-modman-transfer.sh import FILE.zip
#
# Runs on Linux (bash) and on Windows (Git Bash).
#   Linux:   zip and unzip (on Arch/CachyOS: sudo pacman -S zip unzip)
#   Windows: 7-Zip for exporting (Git Bash has no zip), Git Bash's unzip for importing
#
# Library: exported whole, except deployed.json (it records what is in the game folder of
#   *this* computer) and temporary files. Import replaces the library; the old one is kept
#   as a backup folder next to it, and its deployed.json is carried over.
# Saves (Characters): exported whole; import merges them, the newer file wins, nothing is
#   deleted.
# Close dao-modman and the game first. After an import: start dao-modman and apply (a).
#
# Overrides: DAO_LIBRARY (the library folder), DAO_USER_DIR (the game's user folder,
# ".../Documents/BioWare/Dragon Age"), SEVENZIP (path to 7z.exe).
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }

TEMP_DIR=""  # removed on exit
trap '[[ -n "$TEMP_DIR" ]] && rm -rf "$TEMP_DIR"' EXIT

case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) WINDOWS=1 ;;
    *) WINDOWS=0 ;;
esac

# -- where things are --------------------------------------------------------------------

library_dir() {
    if [[ -n "${DAO_LIBRARY:-}" ]]; then echo "$DAO_LIBRARY"; return; fi
    if [[ -n "${XDG_DATA_HOME:-}" ]]; then echo "$XDG_DATA_HOME/dao-modman"; return; fi
    if (( WINDOWS )); then
        echo "$(cygpath -u "$LOCALAPPDATA")/dao-modman"
    else
        echo "$HOME/.local/share/dao-modman"
    fi
}

steam_libraries() {
    # Steam's own folders, plus the extra libraries listed in libraryfolders.vdf
    local root
    for root in "$HOME/.local/share/Steam" "$HOME/.steam/steam" \
                "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam"; do
        [[ -d "$root/steamapps" ]] || continue
        echo "$root"
        if [[ -f "$root/steamapps/libraryfolders.vdf" ]]; then
            sed -n 's/^[[:space:]]*"path"[[:space:]]*"\(.*\)".*/\1/p' \
                "$root/steamapps/libraryfolders.vdf"
        fi
    done
}

user_dir() {
    if [[ -n "${DAO_USER_DIR:-}" ]]; then echo "$DAO_USER_DIR"; return; fi
    if (( WINDOWS )); then
        # the real Documents folder (OneDrive may have moved it)
        local docs
        docs=$(powershell.exe -NoProfile -Command "[Environment]::GetFolderPath('MyDocuments')" \
               | tr -d '\r')
        echo "$(cygpath -u "$docs")/BioWare/Dragon Age"
        return
    fi
    local lib id dir
    while IFS= read -r lib; do
        for id in 47810 17450; do  # Ultimate Edition, then Origins
            dir="$lib/steamapps/compatdata/$id/pfx/drive_c/users/steamuser/Documents/BioWare/Dragon Age"
            if [[ -d "$dir" ]]; then echo "$dir"; return; fi
        done
    done < <(steam_libraries | awk '!seen[$0]++')
    die "game user folder not found: set DAO_USER_DIR=\".../Documents/BioWare/Dragon Age\""
}

# -- zipping -----------------------------------------------------------------------------

sevenzip() {
    local exe
    for exe in "${SEVENZIP:-}" "$(command -v 7z 2>/dev/null || true)" \
               "/c/Program Files/7-Zip/7z.exe" "/c/Program Files (x86)/7-Zip/7z.exe"; do
        if [[ -n "$exe" && -x "$exe" ]]; then echo "$exe"; return; fi
    done
    die "7-Zip not found: install it, or set SEVENZIP=/path/to/7z.exe"
}

need() {
    command -v "$1" >/dev/null || die "$1 not found (on Arch/CachyOS: sudo pacman -S zip unzip)"
}

# Add DIR/NAME to ZIP as NAME/..., leaving out the given paths (relative, under NAME).
zip_add() {
    local zip="$1" dir="$2" name="$3"
    shift 3
    if (( WINDOWS )); then
        local -a excludes=()
        local pattern
        for pattern in "$@"; do excludes+=("-x!${pattern//\//\\}"); done
        # 7z is a Windows program: Windows paths, and no path conversion by Git Bash.
        # Store, don't compress (-mx=0): the library is mostly compressed mod archives
        # already, so compressing them is slow for no gain. -bb0 drops the file list,
        # -bsp1 keeps the progress line, so a multi-GB export does not look frozen.
        ( cd "$dir" && MSYS2_ARG_CONV_EXCL='*' "$(sevenzip)" a -tzip -mx=0 -bb0 -bso0 -bsp1 \
              "$(cygpath -w "$zip")" "$name" "${excludes[@]}" )
    else
        need zip
        local -a excludes=()
        local pattern
        for pattern in "$@"; do excludes+=(-x "$pattern"); done
        # -0: store, don't compress (see the 7z branch above). Fast enough to stay quiet.
        ( cd "$dir" && zip -r -0 -q -y "$zip" "$name" "${excludes[@]}" )
    fi
}

# -- export ------------------------------------------------------------------------------

do_export() {
    local out="${1:-$HOME/dao-modman-transfer-$(date +%Y-%m-%d).zip}"
    local lib saves stage libname
    lib=$(library_dir)
    saves="$(user_dir)/Characters"
    [[ -d "$lib" ]] || die "no dao-modman library at $lib"
    [[ "$out" == *.zip ]] || die "the file name must end in .zip: $out"
    out="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"
    libname=$(basename "$lib")
    [[ "$libname" != Characters ]] || die "the library folder must not be called Characters"

    stage=$(mktemp -d)
    TEMP_DIR="$stage"
    {
        echo "dao-modman transfer"
        echo "created: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "from: $(uname -s) $(hostname)"
        echo "library-folder: $libname"
        echo "library: $lib"
        echo "saves: $saves"
    } > "$stage/transfer.txt"

    echo "exporting $lib and $saves"
    rm -f "$out"
    zip_add "$out" "$stage" transfer.txt
    zip_add "$out" "$(dirname "$lib")" "$libname" \
        "$libname/deployed.json" "$libname/deployed.json.*" \
        "$libname/dao-modman.lock" "$libname/dao-modman.port" \
        "$libname/.git/*" "$libname/mods/.import-*" "$libname/*.tmp"
    if [[ -d "$saves" ]]; then
        zip_add "$out" "$(dirname "$saves")" Characters
    else
        echo "note: no saves at $saves"
    fi
    echo "wrote $out ($(du -h "$out" | cut -f1))"
}

# -- import ------------------------------------------------------------------------------

do_import() {
    local zip="${1:-}"
    [[ -n "$zip" && -f "$zip" ]] || die "usage: $0 import FILE.zip"
    need unzip
    local lib saves work libname
    lib=$(library_dir)
    saves="$(user_dir)/Characters"
    zip="$(cd "$(dirname "$zip")" && pwd)/$(basename "$zip")"

    # unpack next to the library: then moving it into place is a rename, not a copy
    mkdir -p "$(dirname "$lib")"
    work=$(mktemp -d "$(dirname "$lib")/.dao-modman-import.XXXXXX")
    TEMP_DIR="$work"
    unzip -q "$zip" -d "$work"
    [[ -f "$work/transfer.txt" ]] || die "$zip is not a dao-modman transfer file"
    libname=$(sed -n 's/^library-folder: //p' "$work/transfer.txt" | tr -d '\r')
    [[ -n "$libname" && "$libname" != */* && -d "$work/$libname" ]] \
        || die "$zip has no library folder"
    if [[ "$libname" != library ]]; then mv "$work/$libname" "$work/library"; fi
    sed 's/^/  /' "$work/transfer.txt"

    if [[ -d "$lib" ]]; then
        local backup="$lib.before-import-$(date +%Y%m%d-%H%M%S)"
        mv "$lib" "$backup"
        echo "previous library kept as $backup"
        # what is applied in this computer's game folder stays recorded
        if [[ -f "$backup/deployed.json" ]]; then
            cp -p "$backup/deployed.json" "$work/library/"
        fi
    fi
    mv "$work/library" "$lib"
    echo "library: $lib"

    if [[ -d "$work/Characters" ]]; then
        mkdir -p "$saves"
        cp -r -u --preserve=timestamps "$work/Characters/." "$saves/"
        echo "saves merged into $saves (newer files win)"
    fi
    echo "done. Start dao-modman and apply (a)."
}

case "${1:-}" in
    export) shift; do_export "$@" ;;
    import) shift; do_import "$@" ;;
    *) echo "usage: $0 export [FILE.zip] | import FILE.zip" >&2; exit 2 ;;
esac
