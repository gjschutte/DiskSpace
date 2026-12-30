# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

DiskSpace is a local web app that shows what takes up space on a Mac as a treemap. Python 3.12+ standard library only, plus plain JavaScript and CSS: no dependencies, no build step, no linter configured.

## Commands

```sh
uv run main.py                       # start and open the browser
uv run main.py --no-browser --port 8000
uv run python -m unittest            # all tests
uv run python -m unittest tests.test_scanner.ScannerTest.test_hard_links_count_once
```

The tests cover only the Python side; check changes to `diskspace/static/` in a browser. Static files are read from disk on every request, so a page reload picks up edits, while Python changes need a restart.

## Rules the code depends on

- **Scanning is read-only.** The app never opens or changes the files it measures; the scanner uses only `scandir` and `stat`, and after measuring a whole drive asks macOS how full it is (`used_space()`). `test_scan_changes_nothing` guards this.
- **`actions.py` is the only code that changes the disk**, and all it does is move one item to the Trash after the user confirms it. Never delete, empty the Trash or run the developer commands. The page sends a scan id and a place id, never a path. Only places marked `trash` by `suggestions.py` qualify (not other drives, parts of macOS or the `DEVELOPER` group), and `move_to_trash()` checks again that it is on the home drive and unchanged (for a folder: only that it is still there). Another copy counts only if it is a different file that is not reached through a link. The last copy of a file never goes from a set of duplicates, and from another group only after a second confirmation (`LastCopy`). Tests must never use the real Trash: patch `actions._run`.
- **Never list an iCloud folder that is not downloaded** (`SF_DATALESS`): listing it makes macOS download it.
- **File names are untrusted.** The page inserts them as text (`make()` / `append`), never as HTML.
- **The server is private.** It binds to 127.0.0.1, checks the `Host` header on every request, and requires `X-Token` on every `/api/` call. The token travels in the URL fragment, which `app.js` moves to `sessionStorage`; it must not appear in served pages.
- **The Content-Security-Policy is strict** (`_send` in `server.py`): no inline scripts, `<style>` blocks or `style="..."` attributes, and nothing from other origins. Setting `element.style` from JavaScript is fine. New static files must be added to `PAGES`.

## How it fits together

1. `POST /api/scan` starts `Scanner`'s single background thread. The page polls `/api/status` every 200 ms.
2. The scan builds a `Tree` in memory. `Scanner.tree` is replaced only when a scan finishes, so a cancelled or failed scan leaves the previous result in place.
3. The page fetches one folder at a time with `/api/folder?scan=<scan id>&id=<folder id>`, answered by `Tree.describe()`. An old scan id gives a 404.
4. `/api/suggestions?scan=<scan id>` returns advice for the whole scan. `suggest()` in `suggestions.py` works it out from the finished `Tree` on the first request, and the result is kept in `Tree.suggestions`.
5. `POST /api/show` selects a place from that result in Finder, and `POST /api/trash` moves it to the Trash and marks it `moved`. The tree itself stays a snapshot until the next scan.

`POST /api/reveal` shows any folder of the scan, or a file in it, in Finder. The page sends the scan id, the folder id and the file's name, which must be one the scan found there. `show_in_finder()` only selects: it opens a folder only when Finder would hide it, and never an app (that starts it) or a folder that is only in iCloud (that downloads it).

`/api/find?scan=&q=&kind=&years=` searches the whole tree (`find()` in `search.py`) and sends the 200 biggest matches with the count and size of all. It is one pass without an index, a fraction of a second for a full drive. Two things keep that size honest: further hard links are skipped, and so is a folder inside a matching folder.

A file's details show the suggestions it belongs to: `showAdvice()` compares its path with the places in `/api/suggestions`, where a place without a `length` is a folder that covers everything in it. What `suggest()` cuts off (`MOST_ITEMS`, `MOST_PLACES`) is not found this way.

The start screen also asks `/api/drives`: `list_drives()` in `drives.py` reads `/sbin/mount` and the free space of each drive, with one short deadline because a sleeping network drive can block forever.

Details that span files or are easy to break:

- **Types are sent as positions, not names.** The order of `TYPES` in `filetypes.py` must match `TYPES` in `app.js`. The CSS has a colour pair (`--video`, `--video-2`) and a `t-<name>` class for each type.
- **A folder's id is its index in `Tree.folders`**, where parents always come before their children. `add_up()` relies on that order to total sizes in one reverse pass.
- **Files are not objects.** To keep scans of millions of files small, a `Folder` stores `names` and a flat `array` with three numbers per file: bytes on disk, length, modified time. Bytes on disk is -1 for a further hard link to a file already counted.
- **Size means space on disk** (`st_blocks * 512`), shown in decimal units like Finder.
- **Everything inside a bundle** (`.app`, `.framework` and so on) counts as type `apps`, whatever its extension.
- **Drives:** a scan stays on its starting drive and the Mac's data volume. `/System/Volumes` is skipped because it shows the same files again; `/Volumes` is the one path that crosses drives.
- **Hidden space** is what a drive reports as used minus what the scan found (`Tree.compare()`). Only for a whole local drive: a network share reports its whole device. It can come out negative, because files can share space, and is then left out. Only the top folder's `describe()` carries it.
- **Folder states** (`ok`, `denied`, `cloud`, `drive`) are defined in `scanner.py` and explained to the user by `STATES` in `app.js`.
- `describe()` returns items biggest first, and both the treemap layout and the "Ten biggest" list rely on that.
- **The ring view needs several levels at once**, so in `describe()` a folder item has `inside`: its own items, nested up to `RINGS` levels and only those of at least `RING_SHARE` of the folder on screen. Both numbers must match `app.js`; without the limits an answer could hold the whole scan.
- **`data-key` is a way down through `inside`**: `"3.0.2"` is item 3, its first item, the third in that. Blocks and "Ten biggest" use only the first number, and `small` stands for the smaller items.
- **Suggestions must stay safe advice.** `suggest()` never touches the disk, and its commands are fixed text that never contains a file name. Name, size and age rules apply only to `PERSONAL` areas: not `~/Library`, hidden folders, installed packages, or any folder with an extension (`DOCUMENT`), such as a Photos library. Only the file types in `FILE_KINDS` are suggested on their own. Prefer such broad rules to longer lists of exceptions. Paths are compared through `_plain()`, because a typed path can differ in case. A matched folder claims everything below it, which relies on parents coming first.
- **Suggestions are written for people who are not technical.** Each says what it is, how safe removal is, what happens then and how to do it, in everyday words. Technical terms and commands belong only in the `DEVELOPER` group, which starts closed; a test checks this. Safety labels are sent as positions: `SAFE`, `CHECK`, `FINAL` in `suggestions.py` must match `SAFETY` in `app.js`.
- Browser history entries hold `{scan, folder}`. After a rescan, folder ids change, so `follow(names)` finds its way back by folder name.
