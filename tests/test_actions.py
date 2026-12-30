import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diskspace import actions
from diskspace.actions import ActionError, LastCopy, move_to_trash, show_in_finder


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
        return {"path": str(path), "length": info.st_size, "modified": int(info.st_mtime), "trash": True, "copies": [], **changes}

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
        self.move({"path": str(self.home / "cache"), "length": None, "modified": None, "trash": True, "copies": []})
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

    def test_the_last_copy_elsewhere_needs_another_yes(self):
        copy = self.place("b.mov")
        place = self.place("a.mov", copies=[copy])
        os.remove(copy["path"])
        with self.assertRaises(LastCopy):
            self.move(place)
        self.run.assert_not_called()
        move_to_trash({"places": [place]}, place, str(self.home), last_copy=True)
        self.run.assert_called_once()
        self.run.reset_mock()
        place = self.place("a.mov", copies=[self.place("b.mov")])
        self.move(place)  # the other copy is there, so no question
        self.run.assert_called_once()

    def test_the_same_file_in_another_way_is_not_a_copy(self):
        first, second = self.place("a/film.mov"), self.place("b/film.mov")
        os.remove(second["path"])
        os.link(first["path"], second["path"])
        self.refused(first, second)
        os.remove(second["path"])
        (self.home / "b").rmdir()
        os.symlink(self.home / "a", self.home / "b")
        self.refused(first, second)
        with self.assertRaises(LastCopy):
            self.move({**first, "copies": [second]})
        self.run.assert_not_called()

    def test_a_set_of_duplicates_keeps_one_even_after_a_yes(self):
        first, second = self.place("a.mov"), self.place("b.mov")
        os.remove(second["path"])
        with self.assertRaises(ActionError):
            move_to_trash({"places": [first, second]}, first, str(self.home), last_copy=True)
        self.run.assert_not_called()

    def test_a_folder_that_an_app_makes_again_counts_as_moved(self):
        path = self.home / "cache"
        path.mkdir()

        def run(*command):
            os.rename(path, self.home / "trashed")
            path.mkdir()
            return True

        self.run.side_effect = run
        self.move({"path": str(path), "length": None, "modified": None, "trash": True, "copies": []})
        self.assertTrue((self.home / "trashed").is_dir())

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

    def test_a_hidden_folder_is_opened(self):
        inside = self.home / ".cache" / "uv"
        inside.mkdir(parents=True)
        show_in_finder(str(inside))
        self.run.assert_called_once_with("/usr/bin/open", str(inside))
        self.run.reset_mock()
        path = self.place(".film.mov")["path"]
        show_in_finder(path)  # opening a file would start an app
        self.run.assert_called_once_with("/usr/bin/open", "-R", path)

    def test_a_hidden_app_is_not_started(self):
        app = self.home / ".tools" / "Some.app"
        app.mkdir(parents=True)
        link = self.home / ".tools" / "link"
        link.symlink_to(app)
        for path in (app, link):
            show_in_finder(str(path))
            self.run.assert_called_with("/usr/bin/open", "-R", str(path))

    def test_a_hidden_icloud_folder_is_not_opened(self):
        path = self.home / ".cloud"
        path.mkdir()
        info = mock.Mock(st_mode=path.stat().st_mode, st_flags=actions.SF_DATALESS)
        with mock.patch.object(actions.os, "lstat", return_value=info):
            show_in_finder(str(path))
        self.run.assert_called_once_with("/usr/bin/open", "-R", str(path))


if __name__ == "__main__":
    unittest.main()
