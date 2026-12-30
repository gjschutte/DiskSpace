import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from diskspace import scanner as scanner_module
from diskspace.filetypes import TYPES, file_type
from diskspace.scanner import DENIED, IN_CLOUD, OTHER_DRIVE, READ, SF_DATALESS, ScanError, Scanner

STATIC = Path(scanner_module.__file__).parent / "static"


def scan(path):
    scanner = Scanner()
    scanner.start(str(path))
    scanner.wait(20)
    return scanner


def walk_drives(path, folders):
    """Scan a made-up disk: `folders` maps each folder's path to its drive."""
    class Entry:
        def __init__(self, path):
            self.path, self.name = path, os.path.basename(path)

        def is_dir(self, **options):
            return True

        def stat(self, **options):
            return stat(self.path)

    def stat(path):
        if path not in folders:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_dev=folders[path], st_flags=0)

    listed = []

    def scandir(path):
        listed.append(path)
        inside = [Entry(p) for p in folders if p != path and os.path.dirname(p) == path]
        return mock.MagicMock(__enter__=lambda _: iter(inside), __exit__=lambda *_: False)

    fake = SimpleNamespace(path=os.path, sep=os.sep, stat=stat, scandir=scandir)
    with mock.patch.object(scanner_module, "os", fake):
        return Scanner()._walk(1, path), listed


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

    def test_folders_list_what_is_inside(self):
        self.write("a/b/c/d/e/deep.bin", 4_000_000)
        self.write("a/medium.bin", 1_000_000)
        self.write("a/tiny.bin", 4_096)
        (self.root / "empty").mkdir()
        view = self.look()
        items, names = view["items"], []
        self.assertEqual([item["name"] for item in items], ["a", "empty"])
        self.assertEqual(items[1]["inside"], [])
        self.assertEqual([item["name"] for item in items[0]["inside"]], ["b", "medium.bin"])  # not tiny.bin
        file = items[0]["inside"][1]
        self.assertEqual((file["length"], file["counted"]), (1_000_000, True))
        while items:
            names.append(items[0]["name"])
            items = items[0].get("inside")
        self.assertEqual(names, ["a", "b", "c", "d", "e"])  # five rings, so not deep.bin

    def test_hidden_space(self):
        self.write("in/a.bin", 1_000_000)
        size = self.look()["size"]
        for used, hidden in ((None, 0), (size * 2, size), (size + 10, 0), (size // 2, 0)):
            with self.subTest(used=used), mock.patch.object(scanner_module, "used_space", return_value=used):
                tree = scan(self.root).tree
                self.assertEqual((tree.describe(0)["hidden"], tree.describe(1)["hidden"]), (hidden, 0))

    def test_ring_limits_match_the_page(self):
        script = (STATIC / "app.js").read_text()
        for name in ("RINGS", "RING_SHARE"):
            sent = re.search(rf"const {name} = ([\d.]+);", script)[1]
            self.assertEqual(float(sent), getattr(scanner_module, name))

    def test_unread_folder_has_nothing_inside(self):
        self.write("locked/a.bin", 100_000)
        locked = self.root / "locked"
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        item = self.look()["items"][0]
        self.assertEqual((item["state"], item["inside"]), (DENIED, []))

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

    def test_a_scan_inside_a_tool_folder_is_noticed(self):
        self.write("env/share/deep/a.zip", 10)
        deep = self.root / "env/share/deep"
        self.assertFalse(scan(deep).tree.inside_tool)
        for marker in ("pyvenv.cfg", "CACHEDIR.TAG", "conda-meta"):
            with self.subTest(marker=marker):
                path = self.root / "env" / marker
                if marker == "conda-meta":
                    path.mkdir()
                else:
                    path.write_text("")
                self.assertTrue(scan(deep).tree.inside_tool)
                self.assertFalse(scan(self.root / "env").tree.inside_tool)
                path.rmdir() if path.is_dir() else path.unlink()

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

    def test_scan_opens_no_files(self):
        self.write("a/b.txt", 5_000)
        with mock.patch("builtins.open") as plain, mock.patch("io.open") as from_io, \
                mock.patch("os.open") as low_level:
            view = self.look()
        self.assertEqual(view["files"], 1)
        for opened in (plain, from_io, low_level):
            opened.assert_not_called()

    def test_folder_name_ending_in_a_space(self):
        self.write("Foo /a.txt", 10)
        self.write("Foo/other.txt", 10)
        scanner = scan(f"{self.root}/Foo /")
        again = scan(scanner.status()["path"])
        self.assertEqual([item["name"] for item in again.tree.describe(0)["items"]], ["a.txt"])

    def test_failed_scan_keeps_the_previous_result(self):
        self.write("a.txt", 10)
        scanner = scan(self.root)
        before = scanner.tree
        with mock.patch.object(Scanner, "_measure", side_effect=RuntimeError("broken")):
            scanner.start(str(self.root))
            scanner.wait(10)
        status = scanner.status()
        self.assertEqual(status["state"], "error")
        self.assertIn("broken", status["error"])
        self.assertIs(scanner.tree, before)

    def test_status_is_never_done_without_the_new_tree(self):
        class FinishesWhileRead(Scanner):
            """The scan ends just after the tree has been read."""
            finished = None

            @property
            def tree(self):
                before, self.finished = self.finished, mock.Mock(scan_id=1, path="/x")
                self._state = "done"
                return before

            @tree.setter
            def tree(self, value):
                pass

        scanner = FinishesWhileRead()
        scanner._state = "scanning"
        first, second = scanner.status(), scanner.status()
        self.assertEqual((first["state"], first["scan"]), ("scanning", None))
        self.assertEqual((second["state"], second["scan"]), ("done", 1))

    def test_scan_stays_on_its_own_drives(self):
        tree, listed = walk_drives("/", {
            "/": 1, "/Users": 2, "/System": 1, "/System/Volumes": 1, "/System/Volumes/Data": 2,
            "/Volumes": 1, "/Volumes/USB": 3,
        })
        states = {folder.name: folder.state for folder in tree.folders}
        self.assertEqual(states, {"/": READ, "Users": READ, "System": READ, "Volumes": READ, "USB": OTHER_DRIVE})
        self.assertEqual(tree.other_drives, 1)
        self.assertEqual(sorted(listed), ["/", "/System", "/Users", "/Volumes"])

    def test_volumes_folder_crosses_drives(self):
        tree, listed = walk_drives("/Volumes", {"/Volumes": 1, "/Volumes/USB": 3, "/Volumes/USB/in": 3})
        self.assertEqual({folder.state for folder in tree.folders}, {READ})
        self.assertEqual(tree.other_drives, 0)
        self.assertIn("/Volumes/USB/in", listed)

    def test_page_has_the_same_types(self):
        script = (STATIC / "app.js").read_text()
        listed = re.search(r"const TYPES = \[(.*?)\n\];", script, re.DOTALL).group(1)
        self.assertEqual(tuple(re.findall(r'\["(\w+)",', listed)), TYPES)
        style = (STATIC / "style.css").read_text()
        for name in TYPES:
            for rule in (f".t-{name} ", f"--{name}:", f"--{name}-2:"):
                self.assertIn(rule, style)

    def test_file_type(self):
        for name, expected in {"A.JPG": "images", "x.tar.gz": "archives", "Makefile": "other",
                               "a.unknown": "other", "x.": "other"}.items():
            self.assertEqual(TYPES[file_type(name)], expected, name)


if __name__ == "__main__":
    unittest.main()
