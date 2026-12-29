"""Suggest what could be removed, using only a finished scan.

Nothing on the disk is looked at again, and nothing is changed here. What the
user may move to the Trash from the page is marked with `trash`; see actions.py.
"""

import os
import re
import time
from collections import namedtuple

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
# Not every file of type "archives": virtual machine disks and writable disk
# images can hold the only copy of someone's data.
INSTALLERS = (".dmg", ".pkg", ".xip", ".iso", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar")

# The texts are for people who do not know how a Mac works inside. Technical words
# and Terminal commands belong only in the DEVELOPER group.
TEMPORARY, BACKUP, DOWNLOAD, LOOK, DUPLICATE, DEVELOPER = range(6)
GROUPS = (  # title, explanation, closed at first
    ("Temporary files from apps", "Apps save these to work faster, and normally make them again when needed.", False),
    ("Trash and device backups", "Look through these first. What you delete here cannot be brought back.", False),
    ("Old downloads", "Installers and packed files in Downloads, last changed more than a month ago. "
                      "You often need them only once.", False),
    ("Large files you have not changed for a year", "You may still open or need them: only you can tell.", False),
    ("Files you may have twice", "These have the same size and almost the same name. DiskSpace does not open files, so "
                                 "compare them yourself. The sizes leave out one copy of each.", False),
    ("For software developers", "Files from tools for writing software. If you do not recognise these names, "
                                "leave them alone.", True),
)
SAFE, CHECK, FINAL = range(3)  # same order as SAFETY in app.js

# What a suggestion says. Commands are fixed text: they must never contain a name
# found on the disk.
Advice = namedtuple("Advice", "group name safety what after steps command", defaults=(None,))

GO = ("Click “Show in Finder” below.",)
EMPTY = "Empty the Trash when you are sure. Only then does the space come free."
IN_TRASH = ("It goes to the Trash first. You can put it back until you empty the Trash. "
            "If iCloud or another service syncs it, it also disappears from your other devices.")
# The scan does not know which drives are on a network.
ON_DRIVE = ("On a network drive, Finder may delete it at once, and you cannot put it back. "
            "On other drives it goes to the Trash first.")
LOOK_INSIDE = (*GO, "Open the folder. If you see anything you made yourself or want to keep, stop here.")
INSIDE = (*LOOK_INSIDE, "Otherwise, move everything inside it to the Trash in Finder.", EMPTY)
APP_FOLDER = ("Quit the app if it is open.", *LOOK_INSIDE, "Otherwise, click “Move to Trash”.", EMPTY)
FOLDER = ("Move this folder to the Trash in Finder.", EMPTY)
OPENED = ("Click “Show in Finder” below. Finder hides this folder, so it opens the folder itself.",
          "Move everything inside it to the Trash.", EMPTY)
RUN = "Run this in Terminal:"
HISTORY = {
    "safety": CHECK,
    "what": "Indexes and other caches of a code editor, together with its Local History.",
    "after": "Local History can be the only copy of earlier work, so do not delete the folder itself.",
    "steps": ("In the editor, choose File, then Invalidate Caches.", "Leave the Local History option off."),
}

KNOWN = {  # path inside the home folder: advice
    "Library/Caches/Homebrew": Advice(
        DEVELOPER, "Homebrew downloads", SAFE, "Downloaded packages, and old versions of installed ones.",
        "Homebrew downloads packages again when needed. Old versions of installed packages are removed too.",
        ("To see first what would go, add --dry-run at the end.", RUN), "brew cleanup --prune=all"),
    "Library/Caches/pip": Advice(
        DEVELOPER, "pip cache", SAFE, "Downloaded Python packages.", "pip downloads them again when needed.",
        (RUN,), "python3 -m pip cache purge"),
    ".cache/uv": Advice(
        DEVELOPER, "uv cache", SAFE, "Downloaded Python packages.", "uv downloads them again when needed.",
        (RUN,), "uv cache clean"),
    ".npm/_cacache": Advice(
        DEVELOPER, "npm cache", SAFE, "Downloaded JavaScript packages.", "npm downloads them again when needed.",
        (RUN,), "npm cache clean --force"),
    "Library/Developer/Xcode/DerivedData": Advice(
        DEVELOPER, "Xcode build files", SAFE, "Files that Xcode made while building your projects.",
        "The next build makes them again, and takes longer.", ("Quit Xcode.", *FOLDER)),
    "Library/Caches/JetBrains": Advice(DEVELOPER, "JetBrains caches", **HISTORY),
    ".Trash": Advice(
        BACKUP, "Trash", FINAL, "Things you deleted earlier. They take up space until you empty the Trash.",
        "Everything in the Trash is gone for good.",
        ("Click the Trash in the Dock and look through it.",
         "To keep something, hold Control, click it and choose Put Back.",
         "Click Empty at the top of the window.")),
    "Library/Application Support/MobileSync/Backup": Advice(
        BACKUP, "iPhone and iPad backups", FINAL, "Copies of an iPhone or iPad, kept on this Mac.",
        "You can no longer restore a device from a backup you delete.",
        ("Connect the iPhone or iPad to this Mac.", "Open Finder and click the device in the sidebar.",
         "Click Manage Backups, choose a backup you no longer need and delete it.")),
    "Library/Developer/CoreSimulator/Devices": Advice(
        DEVELOPER, "iOS simulators", FINAL, "Simulated iPhones and iPads, with the apps and data inside them.",
        "The command removes only simulators that your version of Xcode can no longer use, with their data.",
        (RUN,), "xcrun simctl delete unavailable"),
    "Library/Developer/Xcode/Archives": Advice(
        DEVELOPER, "Xcode archives", FINAL, "Finished builds of your apps.",
        "Crash reports of a released app cannot be read without its archive.",
        ("In Xcode, open Window, then Organizer.", "Delete archives of versions that nobody uses any more.")),
    "Library/Developer/Xcode/iOS DeviceSupport": Advice(
        DEVELOPER, "Xcode device support", SAFE, "Files for testing on iPhones and iPads, for each iOS version.",
        "Xcode fetches them again from a connected device.",
        ("In Finder, move the iOS versions you no longer use to the Trash.", EMPTY)),
    "Library/Containers/com.docker.docker/Data": Advice(
        DEVELOPER, "Docker data", FINAL, "All your containers, images and volumes.",
        "The command removes stopped containers, unused networks, untagged images and unused build cache. "
        "Do not delete the folder itself: it holds everything.",
        (RUN,), "docker system prune"),
}
CACHES = "Library/Caches"  # every folder directly inside is a suggestion of its own

# Folders in there that belong to developer tools, in lower case.
DEVELOPER_CACHES = {"bun", "cocoapods", "com.apple.python", "composer", "cypress", "deno", "electron",
                    "electron-builder", "go-build", "golangci-lint", "node-gyp", "org.carthage.carthagekit",
                    "org.swift.swiftpm", "pnpm", "puppeteer", "pylint", "pypoetry", "typescript", "yarn"}
DEVELOPER_PREFIXES = ("com.apple.dt.", "ms-playwright")
# Folder names, in lower case, that do not look like the app they belong to.
APP_NAMES = {
    "com.anthropic.claudefordesktop": "Claude",
    "com.apple.appstore": "App Store",
    "com.apple.itunes": "Music and iTunes",
    "com.apple.mail": "Mail",
    "com.apple.maps": "Maps",
    "com.apple.music": "Music",
    "com.apple.news": "News",
    "com.apple.photos": "Photos",
    "com.apple.podcasts": "Podcasts",
    "com.apple.safari": "Safari",
    "com.apple.safari.safebrowsing": "Safari",
    "com.apple.tv": "TV",
    "com.google.googleupdater": "Google’s updater",
    "com.googlecode.iterm2": "iTerm2",
    "com.microsoft.edgemac": "Microsoft Edge",
    "com.microsoft.teams2": "Microsoft Teams",
    "com.microsoft.vscode": "Visual Studio Code",
    "com.tinyspeck.slackmacgap": "Slack",
    "google": "Google Chrome and other Google apps",
    "net.whatsapp.whatsapp": "WhatsApp",
    "org.mozilla.firefox": "Firefox",
}
MAC_CACHES = {"amsdatamigratortool", "askpermissiond", "cloudkit", "familycircle", "familycircled", "gamekit",
              "geoservices", "passkit"}  # parts of macOS without "com.apple." in their name
MAC_PART, MAC_PARTS = "Part of macOS (", "parts of macOS"
UPDATES = re.compile(r"(?:\.shipit|[-.]updater)$", re.IGNORECASE)
REVERSED = re.compile(r"(?:ai|app|co|com|de|dev|eu|io|me|net|nl|org|tv|us)\.([^.]+)(?:\.(.+))?", re.IGNORECASE)
EMPTY_WORDS = {"app", "application", "client", "desktop", "helper", "mac", "macos", "osx"}

# Files people make or download. Program files and unknown types may be needed by
# something installed, so they are never suggested on their own.
FILE_KINDS = {TYPES.index(name): words for name, words in (
    ("video", "A video"), ("images", "A photo or other picture"), ("audio", "Music or another sound recording"),
    ("documents", "A document"), ("archives", "A packed file or disk image"),
)}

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
DRIVES = {DRIVE_TOP, DRIVE}
PERSONAL = {HOME_TOP, HOME, DOWNLOADS, *DRIVES}


def suggest(tree, home=None, now=None):
    """Groups of suggestions for the whole scan, each with the biggest first."""
    home = home or os.path.realpath(os.path.expanduser("~"))
    now = time.time() if now is None else now
    found = [[] for _ in GROUPS]  # (size, advice, modified, places)
    unchecked = []

    known = {}
    unread = set()
    for path, advice in KNOWN.items():
        folder, exact = _locate(tree, os.path.join(home, path))
        if folder and folder.state == DENIED:
            unchecked.append(advice.name)
            unread.add(folder.id)
        elif exact:
            known[folder.id] = advice
    caches, exact = _locate(tree, os.path.join(home, CACHES))
    if caches and caches.state == DENIED:
        unchecked.append(GROUPS[TEMPORARY][0].lower())
    elif exact:
        for child in caches.folders:
            if child.id not in unread:
                for folder_id, advice in _cache_rules(child):
                    known.setdefault(folder_id, advice)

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
                name = _claimed_by(folder, claims)
                partly.append(name if name == MAC_PARTS else f"part of {name}")
            continue
        advice = known.get(folder.id) or (_project_rule(folder) if parent in PERSONAL else None)
        if advice:
            areas[folder.id] = CLAIMED
            # The names of macOS's own parts mean nothing to most people: mention them once.
            claims[folder.id] = MAC_PARTS if advice.name.startswith(MAC_PART) else advice.name
            if folder.state == DENIED:
                partly.append(claims[folder.id])
            if folder.size >= MIN_SIZE:
                found[advice.group].append((folder.size, advice, None, [(folder, None)]))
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
            _look_at_files(folder, area, now, found, copies)

    denied += dict.fromkeys(partly)  # each name once
    unchecked += denied[:MOST_UNCHECKED]
    if len(denied) > MOST_UNCHECKED:
        unchecked.append(f"{len(denied) - MOST_UNCHECKED} more")

    for (name, _), places in copies.items():
        if len(places) > 1:
            sizes = [size for size, _, _ in places]
            on_drive = any(areas[folder.id] in DRIVES for _, folder, _ in places)
            found[DUPLICATE].append((
                sum(sizes) - max(sizes), _duplicate(name, len(places), on_drive), None,
                [(folder, file) for _, folder, file in places],
            ))
    groups = [_group(tree, home, areas, copies, *words, items) for words, items in zip(GROUPS, found) if items]
    places = [place for group in groups for item in group["items"] for place in item["places"]]
    for number, place in enumerate(places):
        place["id"] = number  # what the page sends back, so that it never has to send a path
    return {"scan": tree.scan_id, "unchecked": unchecked, "groups": groups}


def find_place(answer, number):
    """The suggestion and the place with this id, or None."""
    for group in answer["groups"]:
        for item in group["items"]:
            for place in item["places"]:
                if place["id"] == number:
                    return item, place
    return None


def mark_moved(answer, path):
    """Remember that a path went to the Trash. A file can be in more than one group."""
    for group in answer["groups"]:
        for item in group["items"]:
            for place in item["places"]:
                if place["path"] == path:
                    place["moved"] = True


def _cache_rules(folder):
    """The suggestions for one folder in ~/Library/Caches, as (folder id, advice)."""
    if folder.name == "Google" and any(child.name.startswith("AndroidStudio") for child in folder.folders):
        return [
            (child.id, Advice(DEVELOPER, child.name, **HISTORY) if child.name.startswith("AndroidStudio")
             else _temporary(f"Google {child.name}"))
            for child in folder.folders
        ]
    return [(folder.id, _cache_advice(folder.name))]


def _cache_advice(folder_name):
    plain = folder_name.lower()
    name = _app_name(folder_name)
    if plain in DEVELOPER_CACHES or plain.startswith(DEVELOPER_PREFIXES):
        return Advice(DEVELOPER, folder_name, SAFE, "Files that a developer tool saved to work faster.",
                      "The tool normally downloads or makes them again.", INSIDE)
    if _is_part_of_mac(plain):
        return Advice(TEMPORARY, name, CHECK, "Files that macOS itself saved to work faster.",
                      "macOS normally makes them again. It also clears them itself when space runs low, "
                      "so you can leave them alone.", INSIDE)
    if UPDATES.search(folder_name):
        return Advice(TEMPORARY, name, SAFE, "Downloaded updates for an app, often already installed.",
                      "The app downloads an update again if it still needs one.", APP_FOLDER)
    return _temporary(name)


def _temporary(name):
    return Advice(TEMPORARY, name, SAFE, "Files that an app saved to work faster.",
                  "The app normally makes them again. It may be slower the first time you open it.", APP_FOLDER)


def _is_part_of_mac(plain):
    return plain in MAC_CACHES or plain.startswith("com.apple.") and plain not in APP_NAMES


def _app_name(folder_name):
    """A readable name for a folder in ~/Library/Caches, such as "Spotify" for com.spotify.client."""
    plain = folder_name.lower()
    if plain in APP_NAMES:
        return APP_NAMES[plain]
    if _is_part_of_mac(plain):
        return f"{MAC_PART}{folder_name.removeprefix('com.apple.')})"
    app = UPDATES.sub("", folder_name)
    if app and app != folder_name:
        name = _app_name(app)
        return f"Updates for {name[0].upper()}{name[1:]}"
    parts = REVERSED.fullmatch(folder_name)
    if not parts:
        return folder_name
    company, rest = parts.groups()
    words = [word for word in (rest or "").split(".") if word]
    while words and words[-1].lower() in EMPTY_WORDS:
        words.pop()
    name = (" ".join(words) or company).replace("-", " ")
    return name[0].upper() + name[1:]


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
        return Advice(DEVELOPER, _in_project(folder), SAFE, "JavaScript packages that a project uses.",
                      "Installing the project's packages brings it back.", FOLDER)
    if folder.name in (".venv", "venv") and "pyvenv.cfg" in folder.names:
        return Advice(DEVELOPER, _in_project(folder), CHECK, "A Python environment with the packages of a project.",
                      "You have to make the environment and install its packages again.",
                      ("Check that the project lists its packages, so you can install them again.",
                       *(OPENED if folder.name.startswith(".") else FOLDER)))
    if folder.name == "target" and "CACHEDIR.TAG" in folder.names:
        return Advice(DEVELOPER, _in_project(folder), SAFE, "Files made while building a project.",
                      "The next build makes it again, and takes longer.", FOLDER)
    return None


def _in_project(folder):
    return f"{folder.name} in {folder.parent.name}" if folder.parent else folder.name


def _look_at_files(folder, area, now, found, copies):
    numbers = folder.numbers
    for index, name in enumerate(folder.names):
        size = numbers[index * 3]
        # The size check also skips further hard links, which are -1.
        if size < MIN_SIZE:
            continue
        kind = file_type(name)
        if kind not in FILE_KINDS:
            continue
        length, modified = numbers[index * 3 + 1], numbers[index * 3 + 2]
        copies.setdefault((COPY_ENDING.sub("", name), length), []).append((size, folder, name))
        age = now - modified
        if area == DOWNLOADS and age > OLD_DOWNLOAD and name.lower().endswith(INSTALLERS):
            advice = Advice(
                DOWNLOAD, name, CHECK, "An installer or packed file", IN_TRASH,
                (*GO, "If you have already installed or unpacked it, click “Move to Trash”.", EMPTY))
        elif size >= LARGE and age > FORGOTTEN:
            advice = Advice(
                LOOK, name, CHECK, FILE_KINDS[kind], ON_DRIVE if area in DRIVES else IN_TRASH,
                (*GO, "Open the file to see what it is.",
                 "If you no longer need it, move it to the Trash in Finder." if area in DRIVES else
                 "If you no longer need it, click “Move to Trash”. To keep it, you can move it to another drive.", EMPTY))
        else:
            continue
        found[advice.group].append((size, advice, modified, [(folder, name)]))


def _duplicate(name, count, on_drive):
    return Advice(
        DUPLICATE, name, CHECK, f"{count} files that look like copies of each other.",
        ON_DRIVE if on_drive else IN_TRASH,
        (*GO, "Do this for each file, then open and compare them.",
         "If they are the same, keep one and click “Move to Trash” for the others."
         + (" Files on other drives have no such button: move those in Finder." if on_drive else ""), EMPTY))


def _group(tree, home, areas, copies, title, about, closed, found):
    found.sort(key=lambda item: (-item[0], item[1].name.lower()))
    items = []
    for size, advice, modified, places in found[:MOST_ITEMS]:
        items.append({
            "name": advice.name, "size": size, "modified": modified, "safety": advice.safety, "what": advice.what,
            "after": advice.after, "steps": advice.steps, "command": advice.command,
            "places": [_place(tree, home, areas, copies, advice, *place) for place in places[:MOST_PLACES]],
            "morePlaces": max(len(places) - MOST_PLACES, 0),
        })
    return {"title": title, "about": about, "closed": closed, "count": len(found),
            "size": sum(item[0] for item in found), "items": items}


def _place(tree, home, areas, copies, advice, folder, file):
    facts = _facts(tree, folder, file)
    others = []
    if file:
        if advice.group != DUPLICATE:  # a set of duplicates lists its copies itself
            same = copies[COPY_ENDING.sub("", file), facts["length"]]
            others = [place for _, *place in same if place != [folder, file]][:MOST_PLACES]
        trash = areas[folder.id] not in DRIVES
    else:
        trash = advice.group == TEMPORARY and not advice.name.startswith(MAC_PART) and folder.state != DENIED
    return {**facts, "folder": folder.id, "where": _where(facts["path"], home), "trash": trash, "moved": False,
            "copies": [_facts(tree, *place) for place in others]}


def _facts(tree, folder, file):
    """What actions.py needs to check that a file is still the same."""
    length = modified = None
    if file:
        index = folder.names.index(file) * 3
        length, modified = folder.numbers[index + 1:index + 3]
    path = os.path.join(tree.path_of(folder), file or "").rstrip("/")
    return {"path": path, "length": length, "modified": modified}


def _where(path, home):
    """The names to show for a path: from the home folder or the drive, if it is in one."""
    names = path.strip("/").split("/")
    plain = _plain(path).strip("/").split("/")
    names = names[len(names) - len(plain):]  # without /System/Volumes/Data
    start = _plain(home).strip("/").split("/")
    if plain[:len(start)] == start:
        return names[len(start):] or ["Home folder"]
    return names[1:] if plain[0] == "volumes" and len(names) > 1 else names
