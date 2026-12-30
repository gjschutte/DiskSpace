"""List the connected drives and how full they are. Only asks macOS; changes nothing."""

import os
import re
import shutil
import subprocess
import threading
import time

VOLUMES = "/Volumes"
PATIENCE = 2  # seconds for all drives together: a sleeping network drive may never answer

# "<source> on <mount point> (<options>)", for the startup drive and anything directly in /Volumes.
MOUNT = re.compile(r"^.+? on (/|/Volumes/[^/]+) \(([^()]*)\)$")


def _mounts():
    """The path and options of each drive that Finder would show."""
    try:
        result = subprocess.run(["/sbin/mount"], capture_output=True, timeout=PATIENCE)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode:
        return []
    matches = map(MOUNT.match, os.fsdecode(result.stdout).splitlines())
    found = [(match[1], match[2].split(", ")) for match in matches if match]
    return [(path, options) for path, options in found if "nobrowse" not in options]


def _startup_name():
    """macOS keeps a link with the startup drive's name in /Volumes."""
    try:
        for name in os.listdir(VOLUMES):
            path = os.path.join(VOLUMES, name)
            if os.path.islink(path) and os.readlink(path) == "/":
                return name
    except OSError:
        pass
    return "This Mac"


def _measure(drive):
    try:
        usage = shutil.disk_usage(drive["path"])
    except OSError:
        return
    drive["space"] = usage


def used_space(path):
    """How much is in use on the drive that starts at `path`.

    None for anything else, and for a network drive: a share reports its whole device.
    """
    if not os.path.ismount(path):  # most scans: no need to run anything
        return None
    if not any(path == drive and "local" in options for drive, options in _mounts()):
        return None
    try:
        return shutil.disk_usage(path).used
    except OSError:
        return None


def list_drives():
    """The startup drive first, then the others by name. Sizes are None if a drive does not answer."""
    drives = [
        {
            "name": _startup_name() if path == "/" else os.path.basename(path),
            "path": path, "network": "local" not in options, "space": None,
        }
        for path, options in _mounts()
    ]
    threads = [threading.Thread(target=_measure, args=(drive,), daemon=True) for drive in drives]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + PATIENCE
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))

    drives.sort(key=lambda drive: (drive["path"] != "/", drive["name"].lower()))
    answer = []
    for drive in drives:
        space = drive["space"]  # read once: a late thread may still fill it in
        total, used, free = space or (None, None, None)
        answer.append({"name": drive["name"], "path": drive["path"], "network": drive["network"],
                       "total": total, "used": used, "free": free})
    return answer
