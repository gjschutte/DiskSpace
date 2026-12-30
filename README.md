# DiskSpace

See what is taking up space on your Mac. Pick a drive or folder and everything in
it is shown as a block sized by the space it takes and coloured by type, with the
ten biggest items listed beside it.

Measuring only reads: it never changes or opens your files. DiskSpace moves
something to the Trash only when you ask for it in **Suggestions** and confirm it.

## Run it

```sh
uv run main.py
```

The page opens in your browser. Press Ctrl+C in the terminal to stop.
Use `--port 8000` for a fixed port, or `--no-browser` to only print the address.

## Find your way

- Click a folder to go in. Come out with **Up**, Escape, the path at the top or
  the browser's Back button.
- Click a file for its location, size and date.
- **Show in Finder** at the top shows the folder you are in. For a file, it is in
  the file's details.
- A file's details also show the suggestion it belongs to, if there is one. That can
  be about the whole folder the file is in.
- A folder has the colour of the type that takes the most space inside it. The
  strip along its bottom edge shows the full mix.
- The stronger a block's colour, the bigger the item is compared with the others
  in the same folder.
- Items too small for a block are listed under "smaller items".
- **Rings** shows five folder levels at once: the inner ring is this folder, and
  each ring further out is one level deeper. Click any part to open it, or the
  middle to go up. Gaps are items too small to draw. **Blocks** switches back.
- **Find** lists the biggest files of the whole scan, not just of this folder. Narrow
  it down by name, kind or age, or look for folders by name. A folder inside another
  match is not listed again.
- **Suggestions** lists what you could remove from everything in the scan.
- Results are a snapshot. Use **Rescan** after something changes.

## Drives

The start screen lists the connected drives with their free space. Click one to
measure all of it. Network drives can take a while; "Not answering" means a drive
did not report its space in time.

Finder may show more free space, because it also counts space that macOS can
clear when needed. Folders shared by one network device can each report the space
of the whole device.

After measuring a whole drive, a line below the map says how much more is in use
on it than was found, such as storage of macOS itself, snapshots and folders that
could not be read. Click it for an explanation. It is not shown for network
drives, or when the difference is under 1%.

## What the sizes mean

- Sizes are the space used on disk, in the same units as Finder (1 GB is
  1,000,000,000 bytes). This can differ from a file's length.
- A file with several names (hard links) is counted once. Shortcuts (symbolic
  links) are not followed.
- iCloud files that are not downloaded take no space here, and scanning does not
  download them.
- Other drives are not included unless you pick them directly.
- macOS lets copies of a file share space, and keeps snapshots that belong to no
  folder. Totals can therefore differ from those in Finder or System Settings.

## Suggestions

Click a suggestion to see what it is, what happens if you remove it, how to do
that, and where it is. **Show in Finder** opens Finder with the item selected, or
opens the folder itself if Finder hides it.

**Move to Trash** asks you to confirm, and then moves the item. DiskSpace never
empties the Trash, so you can still take things out again. The button appears for
files in your home folder and for temporary files from apps. It is not there for
files on other drives, parts of macOS, device backups and everything for software
developers: those have only written steps.

DiskSpace refuses to move a file that changed after the scan. Apps change their
folders all the time, so for those it checks only that the folder is still there:
look inside first. Under "Files you may have twice", the last copy it can find
always stays. In the other groups it asks you a second time before moving that.

Each suggestion has a label:

- **Usually safe**: apps normally make it again. Still look inside first, because
  a few apps keep other things there too.
- **Check first**: only you can tell whether you still need it.
- **Cannot be undone**: once removed, it is gone for good.

The suggestions are grouped:

- **Temporary files from apps**: what apps and macOS saved to work faster, and
  downloaded updates. Names are worked out from the folder's name.
- **Trash and device backups**: the Trash, and iPhone and iPad backups.
- **Old downloads**: installers and packed files in Downloads older than 30 days.
- **Large files you have not changed for a year**: 100 MB or more.
- **Files you may have twice**: files with the same length and the same name,
  apart from endings such as "(1)" or "copy". DiskSpace does not open files, so
  compare them yourself before deleting one.
- **For software developers**, closed at first: package caches, Xcode, iOS
  simulators, Docker, JetBrains and Android Studio, and `node_modules`, `.venv`
  and Rust `target` folders in your projects. Terminal commands appear only here.

Finds under 10 MB are left out. Large files and duplicates are looked for only
in your home folder and on drives you scan, and only among video, images, audio,
documents and archives. These places are left out:

- `~/Library`, hidden folders, installed code packages, and environments and
  build folders made by tools such as conda and Rust
- any folder with an extension in its name, such as `Photos Library.photoslibrary`
  or `Work.dtBase2`, because it may be a single document
- on other drives, system folders at the top, such as `System` and `Windows`

Folders that could not be read are named in the list, up to a limit.

Less space may come free than shown, because files can share space on disk. A
file can be in more than one group, so do not add the groups up.

## Folders that cannot be read

macOS may ask whether your terminal can access folders such as Documents, and
the scan waits for your answer. To include everything, give the terminal Full
Disk Access in System Settings, under Privacy & Security.

## Privacy

The server is reachable only from this computer, and needs the key in the
address it prints. Results stay in memory and are gone when you stop it.

## Tests

```sh
uv run python -m unittest
```
