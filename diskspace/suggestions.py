"""Suggest what could be removed, using only a finished scan.

Nothing on the disk is looked at again, and nothing is ever removed: the page
shows this as advice.
"""

import os
import re
import time

from .filetypes import TYPES, is_bundle
from .scanner import DENIED

MB = 1_000_000
DAY = 24 * 60 * 60
MIN_SIZE = 10 * MB  # smaller finds are not worth anyone's time
LARGE = 100 * MB
FORGOTTEN = 365 * DAY
OLD_DOWNLOAD = 30 * DAY
MOST_ITEMS = 100   # sent per group
MOST_PLACES = 20   # sent per set of duplicates
ARCHIVES = TYPES.index("archives")

REBUILD, TOOL, LOOK, DUPLICATE = range(4)
GROUPS = (
    ("Can be rebuilt", "Apps and tools make these again when they need them. That can take time or a download."),
    ("Clean up with their own tool", "Check what is inside first. Some of this cannot be brought back."),
    ("Worth a look", "Large or old files. An old date does not prove that a file is unused."),
    ("Possible duplicates", "Same length and same name, apart from endings such as “(1)” or “copy”. DiskSpace "
                            "does not open files, so compare them before deleting. The sizes leave out one copy of each."),
)

FINDER = "Delete it in Finder."
CACHE = "Quit the app this belongs to, then delete the folder in Finder."

# Path inside the home folder, group, name, advice, command. Commands are fixed
# text: they must never contain a name found on the disk.
KNOWN = (
    ("Library/Caches/Homebrew", REBUILD, "Homebrew downloads", "Run this in Terminal.", "brew cleanup --prune=all"),
    ("Library/Caches/pip", REBUILD, "pip cache", "Run this in Terminal.", "python3 -m pip cache purge"),
    (".cache/uv", REBUILD, "uv cache", "Run this in Terminal.", "uv cache clean"),
    (".npm/_cacache", REBUILD, "npm cache", "Run this in Terminal.", "npm cache clean --force"),
    ("Library/Developer/Xcode/DerivedData", REBUILD, "Xcode build files",
     "Quit Xcode, then delete the folder in Finder.", None),
    (".Trash", TOOL, "Trash", "Look through it, then empty the Trash in Finder. This cannot be undone.", None),
    ("Library/Application Support/MobileSync/Backup", TOOL, "iPhone and iPad backups",
     "Connect the device, select it in Finder and choose Manage Backups. A deleted backup cannot be brought back.", None),
    ("Library/Developer/CoreSimulator/Devices", TOOL, "iOS simulators",
     "This removes only simulators that your version of Xcode can no longer use, with the data inside them.",
     "xcrun simctl delete unavailable"),
    ("Library/Developer/Xcode/Archives", TOOL, "Xcode archives",
     "In Xcode, open Window, then Organizer. Keep archives of released apps: they are needed to read crash reports.", None),
    ("Library/Developer/Xcode/iOS DeviceSupport", TOOL, "Xcode device support",
     "Delete the iOS versions you no longer use in Finder. Xcode fetches them again from a connected device.", None),
    ("Library/Containers/com.docker.docker/Data", TOOL, "Docker data",
     "This removes stopped containers, unused networks, untagged images and unused build cache. "
     "Do not delete the folder itself: it holds all your containers and volumes.",
     "docker system prune"),
)
CACHES = "Library/Caches"  # every folder directly inside is a suggestion of its own

# Folders that Finder shows as one document, or that hold backups. Removing a
# single file from inside one would damage it.
SEALED = tuple(
    "." + extension for extension in
    "photoslibrary photolibrary migratedphotolibrary aplibrary imovielibrary theater tvlibrary musiclibrary "
    "fcpbundle logicx band lrlibrary lrdata lrcat-data cocatalog sparsebundle utm pvm vmwarevm vmbundle "
    "backupdb backup previous inprogress interrupted xcarchive xcodeproj pages numbers key rtfd dvdmedia".split()
)
SYSTEM_NAMES = {"Library", "System", "Applications", "private", "usr", "opt", "bin", "sbin"}

# What browsers and Finder (in English or Dutch) add to the name of a copy. A bare
# number is left alone: "Part 1" and "Part 2" are usually different files.
COPY_ENDING = re.compile(r"(?<=\S)(?: \(\d{1,2}\)| (?:copy|kopie)(?: \d{1,2})?)+(?=(?:\.\w+){0,2}$)", re.IGNORECASE)

# Whose files a folder holds. Only personal files are judged by name, size or age.
OUTSIDE, HOME_TOP, HOME, DOWNLOADS, DRIVE, CLAIMED = range(6)
PERSONAL = {HOME_TOP, HOME, DOWNLOADS, DRIVE}


def suggest(tree, home=None, now=None):
    """Groups of suggestions for the whole scan, biggest first."""
    home = home or os.path.realpath(os.path.expanduser("~"))
    now = time.time() if now is None else now
    found = [[] for _ in GROUPS]  # (size, name, modified, advice, command, places)
    unchecked = []

    known = {}
    for path, group, name, advice, command in KNOWN:
        folder, exact = _locate(tree, os.path.join(home, path))
        if folder and folder.state == DENIED:
            unchecked.append(name)
        elif exact:
            known[folder.id] = (group, name, advice, command)
    caches, exact = _locate(tree, os.path.join(home, CACHES))
    if caches and caches.state == DENIED:
        unchecked.append("App caches")
    elif exact:
        for child in caches.folders:
            known.setdefault(child.id, (REBUILD, child.name, CACHE, None))

    starts = {}
    volumes, exact = _locate(tree, "/Volumes")
    if exact:
        starts.update((drive.id, DRIVE) for drive in volumes.folders)
    if os.path.dirname(tree.path) == "/Volumes":
        starts[0] = DRIVE
    folder, exact = _locate(tree, home)
    if exact:
        starts[folder.id] = HOME_TOP

    copies = {}
    areas = bytearray(len(tree.folders))
    for folder in tree.folders:  # parents first, so a claim reaches everything below
        parent = areas[folder.parent.id] if folder.parent else _area_of(os.path.dirname(tree.path), home)
        if parent == CLAIMED:
            areas[folder.id] = CLAIMED
            continue
        rule = known.get(folder.id) or (_project_rule(folder) if parent in PERSONAL else None)
        if rule:
            areas[folder.id] = CLAIMED
            if folder.size >= MIN_SIZE:
                group, name, advice, command = rule
                found[group].append((folder.size, name, None, advice, command, [(folder, None)]))
            continue
        area = areas[folder.id] = starts.get(folder.id) or _step(parent, folder.name)
        if area in PERSONAL:
            _look_at_files(folder, area, now, found[LOOK], copies)

    for (name, _), places in copies.items():
        if len(places) > 1:
            sizes = [size for size, _, _ in places]
            found[DUPLICATE].append((
                sum(sizes) - max(sizes), name, None, f"{len(places)} files that look like copies of each other.", None,
                [(folder, file) for _, folder, file in places],
            ))
    return {
        "scan": tree.scan_id, "unchecked": unchecked,
        "groups": [_group(tree, *words, items) for words, items in zip(GROUPS, found) if items],
    }


def _locate(tree, path):
    """The folder at a path, or the last one on the way there, and whether it is exact."""
    top = tree.path.rstrip("/") + "/"
    if path == tree.path:
        return tree.folders[0], True
    if not path.startswith(top):
        return None, False
    folder = tree.folders[0]
    for name in path[len(top):].split("/"):
        child = next((child for child in folder.folders if child.name == name), None)
        if not child:
            return folder, False
        folder = child
    return folder, True


def _area_of(path, home):
    """The area of a folder above the scan, worked out from its path alone."""
    if path == home or path.startswith(home + "/"):
        area, names = HOME_TOP, path[len(home):].split("/")
    elif path.startswith("/Volumes/"):
        area, names = DRIVE, path.split("/")[3:]
    else:
        return OUTSIDE
    for name in filter(None, names):
        area = _step(area, name)
    return area


def _step(area, name):
    """The area of a folder called `name` inside a folder in `area`."""
    if area == OUTSIDE or name.startswith(".") or is_bundle(name) or name.lower().endswith(SEALED):
        return OUTSIDE
    if area == HOME_TOP:
        return {"Library": OUTSIDE, "Downloads": DOWNLOADS}.get(name, HOME)
    if area == DRIVE and name in SYSTEM_NAMES:
        return OUTSIDE  # another Mac's disk, or a copy of one
    return area


def _project_rule(folder):
    """Folders that a developer's tools can make again, if the evidence is there."""
    if folder.name == "node_modules" and folder.parent and "package.json" in folder.parent.names:
        return REBUILD, _in_project(folder), f"{FINDER} Installing the project's packages brings it back.", None
    if folder.name in (".venv", "venv") and "pyvenv.cfg" in folder.names:
        return (REBUILD, _in_project(folder),
                f"{FINDER} First check that the project lists its packages, so you can install them again.", None)
    if folder.name == "target" and "CACHEDIR.TAG" in folder.names:
        return REBUILD, _in_project(folder), f"{FINDER} The next build makes it again.", None
    return None


def _in_project(folder):
    return f"{folder.name} in {folder.parent.name}" if folder.parent else folder.name


def _look_at_files(folder, area, now, found, copies):
    numbers = folder.numbers
    for index, name in enumerate(folder.names):
        size = numbers[index * 3]
        if size < MIN_SIZE:  # also skips further hard links, which are -1
            continue
        length, modified = numbers[index * 3 + 1], numbers[index * 3 + 2]
        copies.setdefault((COPY_ENDING.sub("", name), length), []).append((size, folder, name))
        age = now - modified
        if area == DOWNLOADS and age > OLD_DOWNLOAD and folder.type_of(name) == ARCHIVES:
            advice = "An installer or archive in Downloads. If you have installed or unpacked it, delete it in Finder."
        elif size >= LARGE and age > FORGOTTEN:
            advice = "If you no longer need it, delete it in Finder, or move it to another drive."
        else:
            continue
        found.append((size, name, modified, advice, None, [(folder, name)]))


def _group(tree, title, about, found):
    found.sort(key=lambda item: (-item[0], item[1].lower()))
    items = []
    for size, name, modified, advice, command, places in found[:MOST_ITEMS]:
        items.append({
            "name": name, "size": size, "modified": modified, "advice": advice, "command": command,
            "places": [
                {"folder": folder.id, "path": os.path.join(tree.path_of(folder), file or "").rstrip("/")}
                for folder, file in places[:MOST_PLACES]
            ],
            "morePlaces": max(len(places) - MOST_PLACES, 0),
        })
    return {"title": title, "about": about, "count": len(found), "size": sum(item[0] for item in found), "items": items}
