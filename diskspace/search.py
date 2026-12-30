"""Find the biggest files or folders of a whole scan. Never touches the disk."""

import heapq
import unicodedata

from .scanner import file_item, folder_item

MOST_FOUND = 200
FILES, FOLDERS = "files", "folders"  # the kinds that are not a position in TYPES


def _plain(text):
    # macOS can store "é" as one character or as two.
    return (text if text.isascii() else unicodedata.normalize("NFC", text)).casefold()


def _files(tree, words, kind, before):
    for folder in tree.folders:
        numbers = folder.numbers
        for index, name in enumerate(folder.names):
            size = numbers[index * 3]
            if size < 0:
                continue  # another name of a file that is already in the list
            if before is not None and numbers[index * 3 + 2] >= before:
                continue
            if words and words not in _plain(name):
                continue
            if kind != FILES and folder.type_of(name) != kind:
                continue
            yield size, folder.id, index


def _folders(tree, words):
    """Leaves out a match inside another match: its size is already in there."""
    covered = bytearray(len(tree.folders))
    for folder in tree.folders[1:]:  # parents come first
        if covered[folder.parent.id]:
            covered[folder.id] = 1
        elif words in _plain(folder.name):
            covered[folder.id] = 1
            yield folder.size, folder.id, None


def find(tree, words="", kind=FILES, before=None):
    """The biggest matches, and how many there are in all.

    `kind` is FILES, FOLDERS or a position in TYPES. `before` is a time: only files last
    changed earlier. Folders have no date, so it does not apply to them.
    """
    words = _plain(words)
    count = total = 0

    def counted(matches):
        nonlocal count, total
        for match in matches:
            count += 1
            total += match[0]
            yield match

    matches = _folders(tree, words) if kind == FOLDERS else _files(tree, words, kind, before)
    biggest = heapq.nlargest(MOST_FOUND, counted(matches), key=lambda match: match[0])
    items = []
    for _, number, index in biggest:
        folder = tree.folders[number]
        item = folder_item(folder) if index is None else file_item(folder, index)
        parent = folder.parent if index is None else folder
        items.append({**item, "parent": {"folder": parent.id, "path": tree.path_of(parent)}})
    return {"scan": tree.scan_id, "count": count, "size": total, "items": items}
