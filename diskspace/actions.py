"""The only code that changes anything on the disk: moving one suggested item to
the Trash, after the user confirms it. Nothing is ever deleted for good.
"""

import os
import stat
import subprocess

# Unlike a Finder command, this reports an error where there is no Trash, instead
# of deleting at once. The path is passed as an argument, never as part of the script.
TRASH_SCRIPT = """
ObjC.import("Foundation");
function run(argv) {
  const url = $.NSURL.fileURLWithPath(argv[0]);
  if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError(url, null, null)) throw new Error("refused");
}
"""


class ActionError(Exception):
    pass


def show_in_finder(path):
    if not os.path.lexists(path):
        raise ActionError("It is no longer there. Rescan to update the suggestions.")
    if not _run("/usr/bin/open", "-R", path):
        raise ActionError("Finder could not show it.")


def move_to_trash(item, place, home=None):
    """Move one place of a suggestion to the Trash, if it is still what the scan found."""
    if not place["trash"]:
        raise ActionError("DiskSpace does not move this item. Use the steps above.")
    path = place["path"]
    home = home or os.path.realpath(os.path.expanduser("~"))
    if not _is_unchanged(place):
        raise ActionError("It was changed or removed after the scan, so DiskSpace left it alone. Rescan and look again.")
    try:
        same_drive = os.lstat(path).st_dev == os.lstat(home).st_dev
    except OSError:
        same_drive = False
    # A link on the way there could lead to something else than the scan saw.
    if not same_drive or os.path.realpath(os.path.dirname(path)) != os.path.dirname(path):
        raise ActionError("DiskSpace moves only items in your home folder. Use Finder for this one.")
    others = [other for other in item["places"] if other is not place]
    if others and not any(map(_is_unchanged, others)):
        raise ActionError("This is the last copy that DiskSpace can find, so it stays where it is.")
    if not _run("/usr/bin/osascript", "-l", "JavaScript", "-e", TRASH_SCRIPT, path) or os.path.lexists(path):
        raise ActionError("macOS did not allow this. You can still do it yourself in Finder.")


def _is_unchanged(place):
    try:
        now = os.lstat(place["path"])
    except OSError:
        return False
    if place["length"] is None:
        return stat.S_ISDIR(now.st_mode)
    return stat.S_ISREG(now.st_mode) and (now.st_size, int(now.st_mtime)) == (place["length"], place["modified"])


def _run(*command):
    try:
        return subprocess.run(command, capture_output=True).returncode == 0
    except OSError:
        return False
