"""Measure a folder without changing it.

Only listings and file attributes are read; no file is ever opened.
"""

import gc
import os
import threading
import time
from array import array

from .drives import used_space
from .filetypes import APPS, OTHER, TYPES, file_type, is_bundle

SF_DATALESS = 0x40000000  # macOS: contents live in iCloud and are not on this disk

# Found at the top of a conda environment, a build or cache folder, and a Python
# environment: everything below belongs to a tool.
TOOL_MARKERS = ("conda-meta", "CACHEDIR.TAG", "pyvenv.cfg")

# The ring view shows this many levels at once, and in them only what takes at least
# this share of the folder on screen. RING_SHARE must match app.js.
RINGS = 5
RING_SHARE = 0.003

# Less hidden space than this share of what is in use is not worth mentioning.
HIDDEN_SHARE = 0.01

# Why a folder's contents are missing from the results.
READ, DENIED, IN_CLOUD, OTHER_DRIVE = "ok", "denied", "cloud", "drive"


class ScanError(Exception):
    """A problem to show to the person using the app."""


class Folder:
    __slots__ = ("id", "name", "parent", "folders", "names", "numbers",
                 "size", "files", "mix", "state", "in_bundle")

    def __init__(self, id, name, parent, in_bundle):
        self.id = id
        self.name = name
        self.parent = parent
        self.in_bundle = in_bundle
        self.folders = []
        self.names = []
        # Three numbers per file: bytes on disk, length, modified time. Bytes on
        # disk is -1 for another name of a hard-linked file already counted.
        self.numbers = array("q")
        self.size = 0
        self.files = 0
        self.mix = [0] * len(TYPES)
        self.state = READ

    def type_of(self, name):
        return APPS if self.in_bundle else file_type(name)


def folder_item(folder):
    """A folder as the page gets it."""
    return {
        "folder": folder.id, "name": folder.name, "size": folder.size, "files": folder.files,
        "mix": folder.mix, "state": folder.state,
        "type": folder.mix.index(max(folder.mix)) if folder.size else OTHER,
    }


def file_item(folder, index):
    """A file as the page gets it."""
    name = folder.names[index]
    size, length, modified = folder.numbers[index * 3:index * 3 + 3]
    return {
        "name": name, "size": max(size, 0), "length": length, "modified": modified,
        "type": folder.type_of(name), "counted": size >= 0,
    }


def _is_inside_tool(path):
    """Whether a folder above this one has one of TOOL_MARKERS. Looks, but opens nothing."""
    while (above := os.path.dirname(path)) != path:
        for marker in TOOL_MARKERS:
            try:
                os.stat(os.path.join(above, marker))
                return True
            except OSError:
                pass
        path = above
    return False


class Tree:
    """The finished result of one scan."""

    def __init__(self, scan_id, path):
        self.scan_id = scan_id
        self.path = path
        self.folders = []  # parents always come before their children
        self.finished = 0.0
        self.unreadable = 0
        self.in_cloud = 0
        self.other_drives = 0
        self.hidden = 0  # in use on the drive, but in nothing the scan found
        self.inside_tool = False  # the scan started below a folder with one of TOOL_MARKERS
        self.suggestions = None  # worked out when first asked for

    def add(self, name, parent=None):
        inherited = parent.in_bundle if parent else any(map(is_bundle, self.path.split(os.sep)))
        folder = Folder(len(self.folders), name, parent, inherited or is_bundle(name))
        self.folders.append(folder)
        if parent:
            parent.folders.append(folder)
        return folder

    def add_up(self):
        for folder in reversed(self.folders):
            parent = folder.parent
            if parent:
                parent.size += folder.size
                parent.files += folder.files
                for index, size in enumerate(folder.mix):
                    parent.mix[index] += size

    def compare(self, used):
        """Work out the hidden space. `used` is None if the scan was not of a whole drive."""
        # Files can share space, so a scan can also find more than is in use.
        if used and used - self.folders[0].size >= used * HIDDEN_SHARE:
            self.hidden = used - self.folders[0].size

    def trail(self, folder):
        """The folders from the top of the scan down to this one."""
        steps = []
        while folder:
            steps.append(folder)
            folder = folder.parent
        return steps[::-1]

    def path_of(self, folder):
        return os.path.join(self.path, *(step.name for step in self.trail(folder)[1:]))

    def _items(self, folder, smallest, least, rings):
        """What is directly inside a folder and at least `smallest`, biggest first.

        Folders in it also list what they hold, `rings` levels deep and at least `least`.
        """
        items = [
            {
                **folder_item(child),
                "inside": self._items(child, least, least, rings - 1) if rings and child.size >= least else [],
            }
            for child in folder.folders if child.size >= smallest
        ]
        items += [file_item(folder, index) for index in range(len(folder.names))
                  if max(folder.numbers[index * 3], 0) >= smallest]
        items.sort(key=lambda item: (-item["size"], item["name"].lower()))
        return items

    def describe(self, folder_id):
        """Everything directly inside one folder, biggest first."""
        folder = self.folders[folder_id]
        # An empty folder has nothing to draw, and no limit to stop at.
        least = max(folder.size * RING_SHARE, 1)
        items = self._items(folder, 0, least, RINGS - 1)

        return {
            "scan": self.scan_id, "folder": folder.id, "state": folder.state,
            "trail": [{"folder": step.id, "name": step.name} for step in self.trail(folder)],
            "path": self.path_of(folder),
            "size": folder.size, "files": folder.files, "mix": folder.mix, "items": items,
            "finished": self.finished, "unreadable": self.unreadable,
            "inCloud": self.in_cloud, "otherDrives": self.other_drives,
            "hidden": 0 if folder.parent else self.hidden,
        }


class Scanner:
    """Runs one scan at a time and keeps the latest finished tree in memory."""

    def __init__(self):
        self.tree = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._scans = 0
        self._state = "idle"
        self._error = ""
        self._files = self._bytes = 0
        self._current = ""

    def start(self, path):
        path = os.path.expanduser(path)
        if not os.path.isabs(path):
            raise ScanError("Enter the full path of a folder, such as ~/Downloads.")
        try:
            path = os.path.realpath(path)
            is_folder = os.path.isdir(path)
        except ValueError:  # a character no path can contain
            is_folder = False
        if not is_folder:
            raise ScanError("There is no folder at that path.")
        with self._lock:
            if self._state == "scanning":
                raise ScanError("A scan is already running.")
            self._scans += 1
            self._stop.clear()
            self._state, self._error = "scanning", ""
            self._files = self._bytes = 0
            self._current = path
            self._thread = threading.Thread(target=self._run, args=(self._scans, path), daemon=True)
            self._thread.start()

    def cancel(self):
        self._stop.set()

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    def status(self):
        # The state comes first: the scan sets it last, so "done" always goes
        # with the new tree.
        state = self._state
        tree = self.tree
        return {
            "state": state, "error": self._error, "files": self._files,
            "bytes": self._bytes, "current": self._current,
            "scan": tree.scan_id if tree else None, "path": tree.path if tree else None,
        }

    def _run(self, scan_id, path):
        # A scan allocates millions of long-lived objects; pausing the garbage
        # collector keeps it from re-examining them all again and again.
        gc.disable()
        try:
            tree = self._walk(scan_id, path)
            if tree:
                self.tree = tree
            self._state = "done" if tree else "cancelled"
        except Exception as error:
            self._error = f"The scan stopped unexpectedly: {error}"
            self._state = "error"
        finally:
            tree = None
            gc.enable()
            gc.collect()

    def _walk(self, scan_id, path):
        tree = Tree(scan_id, path)
        tree.inside_tool = _is_inside_tool(path)
        root = tree.add(os.path.basename(path) or path)
        info = os.stat(path)
        drives = {info.st_dev}
        try:
            # The Mac's own disk is two joined volumes: "/" and its data volume.
            drives.add(os.stat("/System/Volumes/Data").st_dev)
        except OSError:
            pass
        any_drive = path == "/Volumes"

        pending = [(root, path)]
        if getattr(info, "st_flags", 0) & SF_DATALESS:
            root.state = IN_CLOUD
            tree.in_cloud += 1
            pending = []
        linked = set()
        while pending:
            if self._stop.is_set():
                return None
            folder, folder_path = pending.pop()
            self._current = folder_path
            try:
                with os.scandir(folder_path) as entries:
                    for entry in entries:
                        self._measure(entry, folder, tree, drives, any_drive, linked, pending)
            except FileNotFoundError:
                pass  # it disappeared while we were scanning
            except OSError:
                folder.state = DENIED
                tree.unreadable += 1
            folder.files = len(folder.names)
            self._files += folder.files
            self._bytes += folder.size
        tree.add_up()
        tree.compare(used_space(path))
        tree.finished = time.time()
        return tree

    def _measure(self, entry, folder, tree, drives, any_drive, linked, pending):
        try:
            info = entry.stat(follow_symlinks=False)
            is_folder = entry.is_dir(follow_symlinks=False)
        except FileNotFoundError:
            return
        except OSError:
            tree.unreadable += 1
            return

        if is_folder:
            if entry.path == "/System/Volumes":
                return  # the same files again, seen from the other side
            child = tree.add(entry.name, folder)
            if getattr(info, "st_flags", 0) & SF_DATALESS:
                child.state = IN_CLOUD  # listing it would make macOS download it
                tree.in_cloud += 1
            elif info.st_dev not in drives and not any_drive:
                child.state = OTHER_DRIVE
                tree.other_drives += 1
            else:
                pending.append((child, entry.path))
            return

        size = info.st_blocks * 512
        if info.st_nlink > 1:
            identity = (info.st_dev, info.st_ino)
            if identity in linked:
                size = -1
            linked.add(identity)
        folder.names.append(entry.name)
        folder.numbers.extend((size, info.st_size, int(info.st_mtime)))
        if size > 0:
            folder.size += size
            folder.mix[folder.type_of(entry.name)] += size
