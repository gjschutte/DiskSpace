import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diskspace import actions
from diskspace.actions import ActionError, move_to_trash, show_in_finder


class ActionsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        # Never the real Trash: this stands in for the macOS tools.
        patch = mock.patch.object(actions, "_run", side_effect=self.run_tool)
        self.run = patch.start()
        self.addCleanup(patch.stop)

    def run_tool(self, *command):
        if command[0].endswith("osascript"):
            os.rename(command[-1], self.home / "trashed")
        return True

    def place(self, name="a.mov", **changes):
        path = self.home / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("hello")
        info = path.stat()
        return {"path": str(path), "length": info.st_size, "modified": int(info.st_mtime), "trash": True, **changes}

    def move(self, place, *others):
        move_to_trash({"places": [place, *others]}, place, str(self.home))

    def refused(self, place, *others):
        with self.assertRaises(ActionError):
            self.move(place, *others)
        self.run.assert_not_called()

    def test_moves_a_file_and_a_folder(self):
        self.move(self.place())
        self.assertEqual((self.home / "trashed").read_text(), "hello")
        (self.home / "trashed").unlink()
        (self.home / "cache").mkdir()
        self.move({"path": str(self.home / "cache"), "length": None, "modified": None, "trash": True})
        self.assertTrue((self.home / "trashed").is_dir())

    def test_the_path_is_an_argument_and_not_part_of_the_script(self):
        place = self.place("$(x)\"'.mov")
        self.move(place)
        *command, script, path = self.run.call_args.args
        self.assertEqual((script, path), (actions.TRASH_SCRIPT, place["path"]))

    def test_refuses_what_is_not_marked(self):
        self.refused(self.place(trash=False))

    def test_refuses_what_changed(self):
        self.refused(self.place(length=4))
        self.refused(self.place(modified=1))
        self.refused(self.place(length=None))
        gone = self.place()
        os.remove(gone["path"])
        self.refused(gone)

    def test_refuses_links(self):
        target = self.place("real/a.mov")
        os.symlink(self.home / "real", self.home / "link")
        self.refused({**target, "path": str(self.home / "link" / "a.mov")})
        os.symlink(target["path"], self.home / "b.mov")
        self.refused({**target, "path": str(self.home / "b.mov")})

    def test_refuses_another_drive(self):
        place = self.place()
        real = os.lstat

        def lstat(path, *args, **options):
            info = real(path, *args, **options)
            return mock.Mock(wraps=info, st_dev=-1, st_mode=info.st_mode) if path == str(self.home) else info

        with mock.patch.object(actions.os, "lstat", lstat):
            self.refused(place)

    def test_keeps_the_last_copy(self):
        first, second = self.place("a.mov"), self.place("b.mov")
        self.move(first, second)
        self.run.reset_mock()
        self.refused(second, first)

    def test_reports_when_macos_refuses(self):
        for answer in (False, True):  # an error, or success while the file is still there
            with self.subTest(answer=answer):
                self.run.side_effect = lambda *command: answer
                with self.assertRaises(ActionError):
                    self.move(self.place())

    def test_show_in_finder(self):
        place = self.place()
        show_in_finder(place["path"])
        self.run.assert_called_once_with("/usr/bin/open", "-R", place["path"])
        with self.assertRaises(ActionError):
            show_in_finder(str(self.home / "gone"))


if __name__ == "__main__":
    unittest.main()
