import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diskspace import search
from diskspace.filetypes import TYPES
from diskspace.scanner import Scanner
from diskspace.search import FOLDERS, find


class SearchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, name, size, modified=None):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        if modified:
            os.utime(path, (modified, modified))
        return path

    def find(self, *args, **options):
        scanner = Scanner()
        scanner.start(str(self.root))
        scanner.wait(20)
        return find(scanner.tree, *args, **options)

    def names(self, *args, **options):
        return [item["name"] for item in self.find(*args, **options)["items"]]

    def test_biggest_first_from_every_folder(self):
        self.write("small.txt", 10_000)
        big = self.write("a/b/big.mov", 300_000)
        self.write("a/middle.zip", 100_000)
        found = self.find()
        self.assertEqual([item["name"] for item in found["items"]], ["big.mov", "middle.zip", "small.txt"])
        self.assertEqual(found["items"][0]["parent"]["path"], str(big.parent))
        self.assertEqual(found["items"][0]["length"], 300_000)

    def test_counts_all_matches_but_sends_the_biggest(self):
        sizes = [self.write(f"{n}.txt", n * 20_000).stat().st_blocks * 512 for n in range(1, 6)]
        with mock.patch.object(search, "MOST_FOUND", 2):
            found = self.find()
        self.assertEqual([item["name"] for item in found["items"]], ["5.txt", "4.txt"])
        self.assertEqual((found["count"], found["size"]), (5, sum(sizes)))

    def test_names(self):
        self.write("Cafe\u0301.txt", 10_000)  # é as two characters
        self.write("other.txt", 10_000)
        for words in ("caf\u00e9", "CAFE\u0301", "\u00c9.t"):
            self.assertEqual(len(self.names(words)), 1, words)
        self.assertEqual(self.names("nothing"), [])

    def test_kinds(self):
        self.write("a.mov", 10_000)
        self.write("Some.app/Contents/b.mov", 10_000)
        self.assertEqual(self.names(kind=TYPES.index("video")), ["a.mov"])
        self.assertEqual(self.names(kind=TYPES.index("apps")), ["b.mov"])

    def test_age(self):
        self.write("old.txt", 10_000, 1_000)
        self.write("new.txt", 10_000, 3_000)
        self.assertEqual(self.names(before=2_000), ["old.txt"])

    def test_a_hard_link_counts_once(self):
        path = self.write("a.txt", 50_000)
        os.link(path, self.root / "b.txt")
        found = self.find()
        self.assertEqual((found["count"], found["size"]), (1, path.stat().st_blocks * 512))

    def test_folders_leave_out_matches_inside_a_match(self):
        self.write("cache/deep/cache/a.txt", 50_000)
        self.write("other/Cache/b.txt", 200_000)
        found = self.find("cache", FOLDERS)
        self.assertEqual([item["parent"]["path"] for item in found["items"]], [str(self.root / "other"), str(self.root)])
        self.assertEqual(found["size"], sum(item["size"] for item in found["items"]))
        self.assertEqual(self.names(self.root.name, FOLDERS), [])  # not the top folder itself


if __name__ == "__main__":
    unittest.main()
