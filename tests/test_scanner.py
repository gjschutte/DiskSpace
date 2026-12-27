import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from diskspace import scanner as scanner_module
from diskspace.filetypes import TYPES, file_type
from diskspace.scanner import DENIED, IN_CLOUD, SF_DATALESS, ScanError, Scanner


def scan(path):
    scanner = Scanner()
    scanner.start(str(path))
    scanner.wait(20)
    return scanner


class ScannerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, name, size):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def look(self):
        return scan(self.root).tree.describe(0)

    def test_sizes_totals_order_and_types(self):
        files = [self.write("a.mp4", 90_000), self.write("in/b.jpg", 200_000),
                 self.write("in/deep/c.py", 50_000)]
        view = self.look()
        on_disk = [path.lstat().st_blocks * 512 for path in files]
        self.assertEqual(view["size"], sum(on_disk))
        self.assertEqual(view["files"], 3)
        self.assertEqual([item["name"] for item in view["items"]], ["in", "a.mp4"])
        folder, video = view["items"]
        self.assertEqual(folder["size"], on_disk[1] + on_disk[2])
        self.assertEqual(TYPES[folder["type"]], "images")
        self.assertEqual(TYPES[video["type"]], "video")
        self.assertEqual(video["length"], 90_000)
        self.assertEqual(sum(view["mix"]), view["size"])

    def test_trail_and_path(self):
        self.write("in/deep/c.py", 10)
        tree = scan(self.root).tree
        deep = next(folder for folder in tree.folders if folder.name == "deep")
        view = tree.describe(deep.id)
        self.assertEqual(view["path"], str(self.root / "in/deep"))
        self.assertEqual([step["name"] for step in view["trail"]], [self.root.name, "in", "deep"])

    def test_symlinks_are_not_followed(self):
        self.write("real/big.bin", 100_000)
        (self.root / "loop").symlink_to(self.root)
        view = self.look()
        self.assertEqual(view["files"], 2)
        self.assertNotIn("folder", next(i for i in view["items"] if i["name"] == "loop"))

    def test_hard_links_count_once(self):
        first = self.write("one.bin", 100_000)
        os.link(first, self.root / "two.bin")
        view = self.look()
        self.assertEqual(view["size"], first.lstat().st_blocks * 512)
        self.assertEqual(sorted(item["counted"] for item in view["items"]), [False, True])

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_unreadable_folder_is_reported(self):
        self.write("ok.txt", 10)
        locked = self.root / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        view = self.look()
        self.assertEqual(view["unreadable"], 1)
        self.assertEqual(next(i for i in view["items"] if i["name"] == "locked")["state"], DENIED)

    def test_folder_kept_in_cloud_is_never_listed(self):
        (self.root / "cloud").mkdir()
        measure, listed, real = Scanner._measure, [], os.scandir

        class Entry:
            def __init__(self, entry):
                self.name, self.path, self.entry = entry.name, entry.path, entry

            def is_dir(self, **options):
                return True

            def stat(self, **options):
                info = self.entry.stat(**options)
                return mock.Mock(st_flags=SF_DATALESS, st_dev=info.st_dev)

        def watched(path):
            listed.append(path)
            return real(path)

        with mock.patch.object(Scanner, "_measure", lambda self, entry, *rest: measure(self, Entry(entry), *rest)), \
                mock.patch.object(scanner_module.os, "scandir", watched):
            view = self.look()
        self.assertEqual(view["items"][0]["state"], IN_CLOUD)
        self.assertEqual(listed, [str(self.root)])

    def test_odd_names(self):
        names = ["<img src=x onerror=alert(1)>.png", "emoji 🎬.mov", "new\nline.txt", ".hidden", "'\"&.py"]
        for name in names:
            self.write(name.replace("/", ":"), 10)
        self.assertEqual({item["name"] for item in self.look()["items"]}, set(names))

    def test_program_folder_counts_as_apps(self):
        self.write("Tool.app/Contents/MacOS/Tool", 50_000)
        self.write("Tool.app/Contents/Resources/pic.png", 90_000)
        self.assertEqual(TYPES[self.look()["items"][0]["type"]], "apps")

    def test_empty_folder(self):
        view = self.look()
        self.assertEqual((view["size"], view["items"]), (0, []))

    def test_bad_paths(self):
        for path in ("", "relative/path", str(self.root / "missing"), str(self.write("f.txt", 1)), "/a\0b"):
            with self.subTest(path=path), self.assertRaises(ScanError):
                Scanner().start(path)

    def test_cancel_keeps_the_previous_result(self):
        self.write("in/a.txt", 10)
        scanner = scan(self.root)
        before = scanner.tree
        reached, proceed = threading.Event(), threading.Event()
        measure = Scanner._measure

        def paused(*args):
            reached.set()
            proceed.wait(10)
            measure(*args)

        with mock.patch.object(Scanner, "_measure", paused):
            scanner.start(str(self.root))
            self.assertTrue(reached.wait(10))
            with self.assertRaises(ScanError):
                scanner.start(str(self.root))
            scanner.cancel()
            proceed.set()
            scanner.wait(10)
        self.assertEqual(scanner.status()["state"], "cancelled")
        self.assertIs(scanner.tree, before)

    def test_scan_changes_nothing(self):
        self.write("a/b.txt", 5_000)
        self.write("c.mov", 90_000)

        def snapshot():
            return {
                str(path): (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_mode)
                for path in [self.root, *self.root.rglob("*")]
                for info in [path.lstat()]
            }

        before = snapshot()
        self.look()
        self.assertEqual(snapshot(), before)

    def test_file_type(self):
        for name, expected in {"A.JPG": "images", "x.tar.gz": "archives", "Makefile": "other",
                               "a.unknown": "other", "x.": "other"}.items():
            self.assertEqual(TYPES[file_type(name)], expected, name)


if __name__ == "__main__":
    unittest.main()
