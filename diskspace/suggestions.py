"""Suggest what could be removed, using only a finished scan.

Nothing on the disk is looked at again, and nothing is ever removed: the page
shows this as advice.
"""

import os
import re
import time

from .filetypes import TYPES, file_type
from .scanner import DENIED, TOOL_MARKERS

MB = 1_000_000
DAY = 24 * 60 * 60
MIN_SIZE = 10 * MB  # smaller finds are not worth anyone's time
LARGE = 100 * MB
FORGOTTEN = 365 * DAY
OLD_DOWNLOAD = 30 * DAY
MOST_ITEMS = 100   # sent per group
MOST_PLACES = 20   # sent per set of duplicates
MOST_UNCHECKED = 10
# Files people make or download. Program files and unknown types may be needed by
# something installed, so they are never suggested on their own.
JUDGED = {TYPES.index(name) for name in ("video", "images", "audio", "documents", "archives")}
# Not every file of type "archives": virtual machine disks and writable disk
# images can hold the only copy of someone's data.
INSTALLERS = (".dmg", ".pkg", ".xip", ".iso", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar")

REBUILD, TOOL, LOOK, DUPLICATE = range(4)
GROUPS = (
    ("Can be rebuilt", "Apps and tools normally make these again when they need them. That can take time or a download."),
    ("Clean up with their own tool", "Check what is inside first. Some of this cannot be brought back."),
    ("Worth a look", "Large or old files. An old date does not prove that a file is unused."),
    ("Possible duplicates", "Same length and same name, apart from endings such as “(1)” or “copy”. DiskSpace "
                            "does not open files, so compare them before deleting. The sizes leave out one copy of each."),
)

FINDER = "Delete it in Finder."
CACHE = ("Look inside first: a few apps also keep data here that they cannot make again. "
         "If it holds only temporary files, quit the app and delete the folder in Finder.")
HISTORY = ("Do not delete the folder: it also holds Local History, which can be the only copy of earlier work. "
           "In the editor, choose File, then Invalidate Caches, and leave the Local History option off.")

# Path inside the home folder, group, name, advice, command. Commands are fixed
# text: they must never contain a name found on the disk.
KNOWN = (
    ("Library/Caches/Homebrew", REBUILD, "Homebrew downloads",
     "Run this in Terminal. It also removes old versions of the packages you installed: "
     "add --dry-run at the end to see first what would go.", "brew cleanup --prune=all"),
    ("Library/Caches/pip", REBUILD, "pip cache", "Run this in Terminal.", "python3 -m pip cache purge"),
    (".cache/uv", REBUILD, "uv cache", "Run this in Terminal.", "uv cache clean"),
    (".npm/_cacache", REBUILD, "npm cache", "Run this in Terminal.", "npm cache clean --force"),
    ("Library/Developer/Xcode/DerivedData", REBUILD, "Xcode build files",
     "Quit Xcode, then delete the folder in Finder.", None),
    ("Library/Caches/JetBrains", TOOL, "JetBrains caches", HISTORY, None),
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

# A folder with an extension may be one document in Finder, a library, an app or
# a backup. Removing a single file from inside would damage it. No list of such
# extensions is ever complete, so any extension counts; "v1.2" has none.
DOCUMENT = re.compile(r"\.[^\W\d][\w-]*$")
SEALED_NAMES = {"photo booth library", "iphoto library"}  # the same, but without an extension
# Single files in here belong to installed packages.
PACKAGES = {"node_modules", "site-packages", "venv", "appdata", "miniconda3", "anaconda3", "miniforge3", "mambaforge"}
SYSTEM_NAMES = {"library", "system", "applications", "private", "usr", "opt", "bin", "sbin", "windows", "program files",
                "program files (x86)", "programdata", "recovery", "$recycle.bin",
                "system volume information"}  # at the top of a drive

# What browsers and Finder (in English or Dutch) add to the name of a copy. A bare
# number is left alone: "Part 1" and "Part 2" are usually different files.
COPY_ENDING = re.compile(r"(?<=\S)(?: \(\d{1,2}\)| (?:copy|kopie)(?: \d{1,2})?)+(?=(?:\.\w+){0,2}$)", re.IGNORECASE)

# Whose files a folder holds. Only personal files are judged by name, size or age.
OUTSIDE, HOME_TOP, HOME, DOWNLOADS, DRIVE_TOP, DRIVE, CLAIMED = range(7)
PERSONAL = {HOME_TOP, HOME, DOWNLOADS, DRIVE_TOP, DRIVE}


def suggest(tree, home=None, now=None):
    """Groups of suggestions for the whole scan, biggest first."""
    home = home or os.path.realpath(os.path.expanduser("~"))
    now = time.time() if now is None else now
    found = [[] for _ in GROUPS]  # (size, name, modified, advice, command, places)
    unchecked = []

    known = {}
    unread = set()
    for path, group, name, advice, command in KNOWN:
        folder, exact = _locate(tree, os.path.join(home, path))
        if folder and folder.state == DENIED:
            unchecked.append(name)
            unread.add(folder.id)
        elif exact:
            known[folder.id] = (group, name, advice, command)
    caches, exact = _locate(tree, os.path.join(home, CACHES))
    if caches and caches.state == DENIED:
        unchecked.append("App caches")
    elif exact:
        for child in caches.folders:
            if child.id not in unread:
                for folder_id, rule in _cache_rules(child):
                    known.setdefault(folder_id, rule)

    above = os.path.dirname(_plain(tree.path))
    starts = {}
    volumes, exact = _locate(tree, "/Volumes")
    if exact:
        starts.update((drive.id, DRIVE_TOP) for drive in volumes.folders)
    if above == "/volumes":
        starts[0] = DRIVE_TOP
    folder, exact = _locate(tree, home)
    if exact:
        starts[folder.id] = HOME_TOP

    area_above = OUTSIDE if tree.inside_tool else _area_of(above, _plain(home))
    copies = {}
    denied, partly = [], []  # names of personal folders, and of suggestions, that could not be read
    claims = {}
    areas = bytearray(len(tree.folders))
    for folder in tree.folders:  # parents first, so a claim reaches everything below
        parent = areas[folder.parent.id] if folder.parent else area_above
        if parent == CLAIMED:
            areas[folder.id] = CLAIMED
            if folder.state == DENIED:
                partly.append(f"part of {_claimed_by(folder, claims)}")
            continue
        rule = known.get(folder.id) or (_project_rule(folder) if parent in PERSONAL else None)
        if rule:
            group, name, advice, command = rule
            areas[folder.id] = CLAIMED
            claims[folder.id] = name
            if folder.state == DENIED:
                partly.append(name)
            if folder.size >= MIN_SIZE:
                found[group].append((folder.size, name, None, advice, command, [(folder, None)]))
            continue
        area = starts.get(folder.id) or _step(parent, folder.name)
        if folder.name.lower() == "library" and parent in (HOME, DOWNLOADS, DRIVE):
            area = OUTSIDE if _is_mac_library(folder) else parent
        if _has_tool_marker(folder):
            area = OUTSIDE
        areas[folder.id] = area
        if area in PERSONAL:
            if folder.state == DENIED:
                denied.append(folder.name)
            _look_at_files(folder, area, now, found[LOOK], copies)

    denied += dict.fromkeys(partly)  # each name once
    unchecked += denied[:MOST_UNCHECKED]
    if len(denied) > MOST_UNCHECKED:
        unchecked.append(f"{len(denied) - MOST_UNCHECKED} more")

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


def _cache_rules(folder):
    """The suggestions for one folder in ~/Library/Caches, as (folder id, rule)."""
    if folder.name == "Google" and any(child.name.startswith("AndroidStudio") for child in folder.folders):
        return [
            (child.id, (TOOL, child.name, HISTORY, None) if child.name.startswith("AndroidStudio")
             else (REBUILD, f"{child.name} in Google", CACHE, None))
            for child in folder.folders
        ]
    return [(folder.id, (REBUILD, folder.name, CACHE, None))]


def _claimed_by(folder, claims):
    while folder.id not in claims:
        folder = folder.parent
    return claims[folder.id]


def _plain(path):
    """A path to compare with: macOS ignores case, and shows its data volume in two places."""
    path = path.casefold()
    data = "/system/volumes/data"
    return path[len(data):] or "/" if path == data or path.startswith(data + "/") else path


def _locate(tree, path):
    """The folder at a path, or the last one on the way there, and whether it is exact."""
    path, start = _plain(path), _plain(tree.path)
    top = start.rstrip("/") + "/"
    if path == start:
        return tree.folders[0], True
    if not path.startswith(top):
        return None, False
    folder = tree.folders[0]
    for name in path[len(top):].split("/"):
        child = next((child for child in folder.folders if child.name.casefold() == name), None)
        if not child:
            return folder, False
        folder = child
    return folder, True


def _area_of(path, home):
    """The area of a folder above the scan, worked out from its plain path alone."""
    if path == home or path.startswith(home + "/"):
        area, names = HOME_TOP, path[len(home):].split("/")
    elif path.startswith("/volumes/"):
        area, names = DRIVE_TOP, path.split("/")[3:]
    else:
        return OUTSIDE
    for name in filter(None, names):
        area = _step(area, name)
    return area


def _step(area, name):
    """The area of a folder called `name` inside a folder in `area`."""
    name = name.lower()
    if area == OUTSIDE or name.startswith(".") or DOCUMENT.search(name):
        return OUTSIDE
    if name in SEALED_NAMES or name in PACKAGES:
        return OUTSIDE
    if area == HOME_TOP:
        return {"library": OUTSIDE, "downloads": DOWNLOADS}.get(name, HOME)
    if area == DRIVE_TOP:
        return OUTSIDE if name in SYSTEM_NAMES else DRIVE  # it may be another Mac's disk
    if name == "library":
        return OUTSIDE  # perhaps a copy of a home folder; suggest() looks inside when it can
    return area


def _has_tool_marker(folder):
    return (any(marker in folder.names for marker in TOOL_MARKERS)
            or any(child.name in TOOL_MARKERS for child in folder.folders))


def _is_mac_library(folder):
    """True for the Library of a copied home folder or system, not just any folder with that name."""
    return any(child.name in ("Application Support", "Caches", "Preferences") for child in folder.folders)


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
        # The size check also skips further hard links, which are -1.
        if size < MIN_SIZE or file_type(name) not in JUDGED:
            continue
        length, modified = numbers[index * 3 + 1], numbers[index * 3 + 2]
        copies.setdefault((COPY_ENDING.sub("", name), length), []).append((size, folder, name))
        age = now - modified
        if area == DOWNLOADS and age > OLD_DOWNLOAD and name.lower().endswith(INSTALLERS):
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
