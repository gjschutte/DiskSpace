"""The only code that changes anything on the disk: moving one suggested item to
the Trash, after the user confirms it. Nothing is ever deleted for good.
"""

import os
import stat
import subprocess

from .scanner import SF_DATALESS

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


class LastCopy(ActionError):
    """The user has to confirm once more."""


def show_in_finder(path):
    try:
        info = os.lstat(path)
    except OSError:
        raise ActionError("It is no longer there. Rescan to see what has changed.") from None
    # Finder hides names that start with a dot, so selecting one shows nothing: open it instead.
    # Not with an extension, because opening an app starts it, and not a folder that is
    # only in iCloud, because opening it makes macOS download it.
    hidden = any(name.startswith(".") for name in path.split(os.sep))
    plain = stat.S_ISDIR(info.st_mode) and not os.path.splitext(path)[1]
    in_cloud = getattr(info, "st_flags", 0) & SF_DATALESS
    if not _run("/usr/bin/open", *(() if hidden and plain and not in_cloud else ("-R",)), path):
        raise ActionError("Finder could not show it.")


def move_to_trash(item, place, home=None, last_copy=False):
    """Move one place of a suggestion to the Trash, if it is still what the scan found.

    `last_copy` means that the user agreed to move the last copy of a file. It
    does not count in a set of duplicates: there, one copy always stays.
    """
    if not place["trash"]:
        raise ActionError("DiskSpace does not move this item. Use the steps above.")
    path = place["path"]
    home = home or os.path.realpath(os.path.expanduser("~"))
    if not _is_unchanged(place):
        raise ActionError("It was changed or removed after the scan, so DiskSpace left it alone. Rescan and look again.")
    try:
        before = os.lstat(path)
        same_drive = before.st_dev == os.lstat(home).st_dev
    except OSError:
        same_drive = False
    if not same_drive or _is_behind_link(path):
        raise ActionError("DiskSpace moves only items in your home folder. Use Finder for this one.")
    is_set = len(item["places"]) > 1
    others = [other for other in item["places"] if other is not place] if is_set else place["copies"]
    if others and not any(_is_copy(other, before) for other in others):
        if is_set:
            raise ActionError("This is the last copy that DiskSpace can find, so it stays where it is.")
        if not last_copy:
            raise LastCopy("This is the last copy that DiskSpace can find. The other copies were moved or changed.")
    if not _run("/usr/bin/osascript", "-l", "JavaScript", "-e", TRASH_SCRIPT, path) or _is_still_there(path, before):
        raise ActionError("macOS did not allow this. You can still do it yourself in Finder.")


def _is_behind_link(path):
    """A link on the way there could lead to something else than the scan saw."""
    return os.path.realpath(os.path.dirname(path)) != os.path.dirname(path)


def _is_copy(place, original):
    """Whether this is still a file of its own, and not the original in another way."""
    if not _is_unchanged(place) or _is_behind_link(place["path"]):
        return False
    try:
        return not os.path.samestat(os.lstat(place["path"]), original)
    except OSError:
        return False


def _is_still_there(path, before):
    """An app can make its folder again at once, so a folder at the path is not enough."""
    try:
        return os.path.samestat(os.lstat(path), before)
    except OSError:
        return False


def _is_unchanged(place):
    """For a folder this says only that it is there: apps change their folders all the time."""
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
