# DiskSpace

See what is taking up space on your Mac. Pick a folder and everything in it is
shown as a block sized by the space it takes and coloured by type, with the ten
biggest items listed beside it.

DiskSpace only reads. It never moves, renames, deletes or opens your files.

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
- A folder has the colour of the type that takes the most space inside it. The
  strip along its bottom edge shows the full mix.
- The stronger a block's colour, the bigger the item is compared with the others
  in the same folder.
- Items too small for a block are listed under "smaller items".
- Results are a snapshot. Use **Rescan** after something changes.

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
