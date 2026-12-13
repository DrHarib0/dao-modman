---
name: sync-docs
description: Keep README.md, the Nexus mod page text (nexus/description.bbcode, nexus/summary.txt) and the Windows zip's packaging/windows/README.txt in step. Use whenever a change touches what dao-modman does or needs (features, hotkeys that the page names, supported platforms, installation, setup wizard, updating, the API key, licensing), whenever README.md, docs/Readme.md, packaging/windows/README.txt or a file in nexus/ is edited, and before starting a release.
---

# Keep README.md and the Nexus page in step

dao-modman's Nexus page is https://www.nexusmods.com/dragonage/mods/7085 (a draft so far). Its
summary and description are kept in `nexus/summary.txt` and `nexus/description.bbcode`.
Nothing sends them yet: until a release job does (see the plan for uploading the Windows zip,
and `nexus-page.yml` in the dao-mods repository for a job that does it), they are pasted into
the page editor by hand. Either way, whatever they say at a release is what players read, so
they must already match dao-modman when the release starts.

The documents have different readers:
- **README.md:** GitHub and PyPI visitors and developers. It covers features, platforms,
  setup on every platform, the CLI, all hotkeys and development.
- **nexus/description.bbcode:** players, most of them on Windows. It covers what dao-modman
  does, installation, compatibility, and links to GitHub for everything else. It has no CLI
  reference, hotkey table or development section.
- **nexus/summary.txt:** the one-line pitch under the page title.
- **packaging/windows/README.txt:** whoever unpacks the Windows zip. It covers starting,
  updating and uninstalling the exe.
- **docs/Readme.md:** the full documentation. The other files link to it; it is not mirrored.

## What goes where

| Fact | README.md | nexus/description.bbcode | nexus/summary.txt | packaging/windows/README.txt |
|---|---|---|---|---|
| Pitch: terminal mod manager for DA:O, Windows and Linux (Steam/Proton), inspired by MO2 | first paragraph | first paragraph | the whole file | first line |
| Main screenshot `docs/img/ui-screenshot-1.png` | after the first paragraph (loaded from `main` on GitHub) | – (the page's gallery has it) | – | – |
| Other screenshots in `docs/img/` (tools, file selection, keys, creator list) | – | – (the page's gallery has them, uploaded by hand) | – | – |
| Why: many mods and tools, all in one place, clean override folder | "Motivation", "This tool does it all" | second paragraph | – | – |
| Beta status | "Setup" (API key paragraph) | third paragraph | – | – |
| Features | "Features" list | "Features" list, same order | a few, briefly | – |
| Taking over installed mods | "Install mid-playthrough" | "Compatibility", "Features" | – | – |
| Platforms: Steam tested on Windows and Proton, other installs, Lutris/Wine, GOG/EA untested, no macOS | "Supported platforms", "Contributing" | "Compatibility" | – | – |
| Windows zip: exe, first start downloads Python, Windows Terminal, "unrecognized app" warning | "Setup" | "Installation" | – | "Starting" |
| Linux install: uv tool / pipx | "Setup" | "Installation" | – | – |
| Setup wizard, personal API key, where to create it, never share it | "Setup" | "Installation" | – | "Starting" (wizard only) |
| Updating (new-version notice, Tools → "Check for a new version", `self update`) | "Setup" | "Installation", one sentence | – | "Updating" |
| Uninstalling | – | – (README.txt in the zip) | – | "Uninstalling" |
| CLI commands, hotkeys, `.rar` tools | "Run", "UI Hotkeys" | – (GitHub link only) | – | – |
| License (MIT) | "License" | "License and disclosure" | – | – |
| AI disclosure | "Disclosure" | "License and disclosure" | – | – |
| Contributing, testers wanted | "Contributing" | "Compatibility", one sentence | – | – |
| Development, releases | "Development" | – (GitHub link only) | – | – |

When a fact changes, change it in every column that has it, in the same commit. If one
side is deliberately left out, say so in the commit message body.

## Checks before committing

- **Features agree:** every item of README.md's "Features" list is in the description's
  "Features" list, in the same order, followed by "Existing installations" (README.md's
  "Install mid-playthrough"). Nothing is there that README.md does not claim: rewording for
  players is fine, new claims are not.
- **Keys and names agree:** any key the description names (Tools `t`, settings `s`) and any
  menu entry match `KEYS` in `src/dao_modman/tui/app.py` and the README's hotkey table.
- **Install commands agree:** package name, `uv tool install`, `pipx install`, the zip's file
  name `dao-modman-windows.zip` and `dao-modman.exe` match README.md,
  `packaging/windows/README.txt` and `.github/workflows/windows-exe.yml`.
- **Links work:** GitHub links point to `DrHarib0/dao-modman` on `main`; Nexus links use
  `https://www.nexusmods.com/dragonage/mods/<id>`.
- **Summary:** `nexus/summary.txt` is one line, at most 255 characters. Nexus collapses line
  breaks and runs of spaces, and it must not be blank.

## BBCode rules for nexus/description.bbcode

Nexus stores the text as BBCode, and the API turns every line break into `<br />`, exactly as
the page editor does. So:
- No Markdown (`**`, `#`, backticks, `[text](url)`). Use `[b]`, `[size=N]`, `[heading]`,
  `[url=…]…[/url]`, `[list][*]…[/list]`.
- Headings: `[heading]Title[/heading]` on its own line, with no blank line before or after
  it.
- Paragraphs are separated by one blank line. Within a paragraph, keep the text on one line.
- Lists: `[list]` and `[/list]` on their own lines, one `[*]` item per line, no blank lines
  in between.
- Tables: one row per line, `[tr][th]…[/th]…[/tr]` / `[tr][td]…[/td]…[/tr]`, between
  `[table]` and `[/table]` lines.
- Every opening tag needs its closing tag (`[*]` has none). Check the counts after editing.
- No `<br />` or other HTML in the file: Nexus adds the `<br />` itself.

Once the page is published, the API's `GET /v3/games/dragonage/mods/7085` (no key needed)
returns the stored description, which shows what Nexus made of it. While it is a draft, that
call answers 403.
