import os
import re
import unittest
from unittest import mock

from diskspace.scanner import DENIED, Tree
from diskspace.suggestions import (
    BACKUP, CHECK, DAY, DEVELOPER, DOWNLOAD, DUPLICATE, FINAL, GROUPS, KNOWN, LOOK, MB, MOST_ITEMS, MOST_UNCHECKED, SAFE,
    TEMPORARY, _app_name, _cache_advice, suggest,
)

HOME = "/Users/me"
NOW = 2_000_000_000
NOTHING = [[] for _ in GROUPS]


def build(files, path=HOME, denied=()):
    """A finished scan of `path`. Files are (path, megabytes, days old)."""
    tree = Tree(1, path)
    folders = {path: tree.add(os.path.basename(path) or path)}

    def folder_at(place):
        if place not in folders:
            parent = folder_at(os.path.dirname(place))
            folders[place] = tree.add(os.path.basename(place), parent)
        return folders[place]

    for place, size, age in files:
        folder = folder_at(os.path.dirname(place))
        size = size * MB if size > 0 else size
        folder.names.append(os.path.basename(place))
        folder.numbers.extend((size, abs(size), NOW - age * DAY))
        folder.size += max(size, 0)
    for place in denied:
        folder_at(place).state = DENIED
    tree.add_up()
    return tree


class SuggestTest(unittest.TestCase):
    def look(self, *files, home=HOME, **options):
        """The names and megabytes suggested in each group."""
        self.answer = suggest(build(files, **options), home, NOW)
        groups = {group["title"]: group for group in self.answer["groups"]}
        return [[(item["name"], item["size"] // MB) for item in groups[title]["items"]] if title in groups else []
                for title, _, _ in GROUPS]

    def test_known_places(self):
        library = f"{HOME}/Library"
        found = self.look(
            (f"{library}/Caches/Homebrew/a", 40, 0), (f"{library}/Caches/com.app/deep/b", 30, 0),
            (f"{library}/Caches/tiny/c", 1, 0), (f"{HOME}/.npm/_cacache/d", 20, 0),
            (f"{HOME}/.Trash/old.mov", 500, 900),
        )
        self.assertEqual(found[DEVELOPER], [("Homebrew downloads", 40), ("npm cache", 20)])
        self.assertEqual(found[TEMPORARY], [("App", 30)])
        self.assertEqual(found[BACKUP], [("Trash", 500)])
        self.assertEqual(found[LOOK], [])

    def test_project_folders_need_their_marker(self):
        for name, marker in (("node_modules", "package.json"), (".venv", ".venv/pyvenv.cfg"),
                             ("venv", "venv/pyvenv.cfg"), ("target", "target/CACHEDIR.TAG")):
            with self.subTest(name=name):
                big = (f"{HOME}/code/app/{name}/x/big", 50, 0)
                self.assertEqual(self.look(big)[DEVELOPER], [])
                self.assertEqual(self.look(big, (f"{HOME}/code/app/{marker}", 0, 0))[DEVELOPER], [(f"{name} in app", 50)])

    def test_nested_matches_count_once(self):
        project = f"{HOME}/app"
        found = self.look(
            (f"{project}/package.json", 0, 0), (f"{project}/node_modules/a/package.json", 0, 0),
            (f"{project}/node_modules/a/node_modules/big.bin", 200, 900),
            (f"{project}/node_modules/b/big.bin", 200, 900),
        )
        self.assertEqual(found[DEVELOPER], [("node_modules in app", 400)])
        self.assertEqual(sum(map(len, found)), 1)

    def test_only_personal_files_are_judged(self):
        for place in (f"{HOME}/Library/x", f"{HOME}/.vscode/extensions/x", f"{HOME}/Tool.app/x",
                      f"{HOME}/Pictures/Photos Library.photoslibrary/originals", f"{HOME}/Film.fcpbundle/x",
                      f"{HOME}/Work.dtBase2/Files", f"{HOME}/Book.scriv", f"{HOME}/miniconda3/pkgs",
                      "/Volumes/PC/Windows/x", "/Volumes/PC/Program Files/x", "/Volumes/PC/Users/me/AppData/x",
                      "/opt/x", "/Users/other/x", "/Volumes/Disk/Library/x", "/Volumes/Disk/private/x",
                      f"{HOME}/Pictures/Photo Booth Library/Pictures", "/Volumes/Disk/2026-01-01.backup/x"):
            with self.subTest(place=place):
                found = self.look(
                    (f"{place}/old.mov", 200, 900), (f"{place}/two/old.mov", 200, 900),
                    (f"{place}/package.json", 0, 0), (f"{place}/node_modules/a", 50, 0), path="/",
                )
                self.assertEqual(found, NOTHING)

    def test_age_and_size_limits(self):
        found = self.look(
            (f"{HOME}/old.mov", 100, 366), (f"{HOME}/recent.mov", 100, 364), (f"{HOME}/small.mov", 99, 900),
            (f"{HOME}/Downloads/in/app.dmg", 10, 31), (f"{HOME}/Downloads/new.dmg", 10, 29),
            (f"{HOME}/Downloads/tiny.dmg", 9, 31), (f"{HOME}/Documents/app.iso", 10, 31),
        )
        self.assertEqual((found[LOOK], found[DOWNLOAD]), ([("old.mov", 100)], [("app.dmg", 10)]))

    def test_duplicates_leave_out_one_copy(self):
        found = self.look(
            (f"{HOME}/a/x.mov", 50, 0), (f"{HOME}/b/x.mov", 50, 0), (f"{HOME}/c/x.mov", 50, 0),
            (f"{HOME}/a/y.mov", 50, 0), (f"{HOME}/b/y.mov", 51, 0),
            (f"{HOME}/a/link.mov", 50, 0), (f"{HOME}/b/link.mov", -1, 0),
        )
        self.assertEqual(found[DUPLICATE], [("x.mov", 100)])
        places = self.answer["groups"][0]["items"][0]["places"]
        self.assertEqual([place["path"] for place in places], [f"{HOME}/{name}/x.mov" for name in "abc"])

    def test_copy_endings_are_ignored(self):
        for first, second, same in (
            ("a.dmg", "a (1).dmg", True), ("a (1).dmg", "a (2).dmg", True), ("a.mov", "a copy.mov", True),
            ("a.mov", "a copy 2.mov", True), ("a.mov", "a kopie.mov", True), ("a.tar.gz", "a (1).tar.gz", True),
            ("a.tar.gz", "a.tar (1).gz", True), ("a", "a copy", False),
            ("Part 1.mov", "Part 2.mov", False), ("a (2019).mov", "a (2020).mov", False),
            ("a.mov", "a copyright.mov", False), ("a.mov", "a (1).mp4", False),
        ):
            with self.subTest(first=first, second=second):
                files = [(f"{HOME}/{name}", 50, 0) for name in (first, second)]
                self.assertEqual(len(self.look(*files)[DUPLICATE]), int(same))
                if same:
                    places = self.answer["groups"][0]["items"][0]["places"]
                    self.assertEqual([place["path"] for place in places], [path for path, _, _ in files])
        self.assertEqual(self.look((f"{HOME}/a.mov", 50, 0), (f"{HOME}/a (1).mov", 51, 0))[DUPLICATE], [])

    def test_scans_from_different_starting_points(self):
        old = f"{HOME}/Downloads/in/old.dmg"
        for path in ("/", "/Users", HOME, f"{HOME}/Downloads", f"{HOME}/Downloads/in"):
            with self.subTest(path=path):
                self.assertEqual(self.look((old, 20, 90), path=path)[DOWNLOAD], [("old.dmg", 20)])
                self.assertEqual(self.answer["groups"][0]["items"][0]["places"][0]["path"], old)
        inside = f"{HOME}/Library/Caches"
        self.assertEqual(self.look((f"{inside}/app/x", 20, 0), path=inside)[TEMPORARY], [("app", 20)])
        self.assertEqual(self.look((f"{inside}/app/old.mov", 200, 900), path=f"{inside}/app"), NOTHING)
        for path in ("/Volumes", "/Volumes/USB", "/Volumes/USB/films"):
            self.assertEqual(self.look(("/Volumes/USB/films/old.mov", 200, 900), path=path)[LOOK], [("old.mov", 200)])

    def test_unreadable_places_are_named(self):
        self.look(denied=[f"{HOME}/.Trash", f"{HOME}/Library/Caches"])
        self.assertEqual(self.answer["unchecked"], ["Homebrew downloads", "pip cache", "JetBrains caches", "Trash", "temporary files from apps"])

    def test_only_files_people_make_are_judged(self):
        for name in ("lib.dylib", "a.msi", "data.unknown", "model", "x.o"):
            with self.subTest(name=name):
                self.assertEqual(self.look((f"{HOME}/a/{name}", 200, 900), (f"{HOME}/b/{name}", 200, 900)), NOTHING)

    def test_conda_environments_are_left_alone(self):
        old = (f"{HOME}/tools/env/share/old.zip", 200, 900)
        self.assertEqual(self.look(old)[LOOK], [("old.zip", 200)])
        self.assertEqual(self.look(old, (f"{HOME}/tools/env/conda-meta/history", 0, 0))[LOOK], [])

    def test_scans_inside_a_tool_folder(self):
        path = f"{HOME}/app/target/debug"
        tree = build([(f"{path}/a.zip", 200, 900), (f"{path}/in/a.zip", 200, 900)], path=path)
        self.assertEqual(len(suggest(tree, HOME, NOW)["groups"]), 2)
        tree.inside_tool = True
        self.assertEqual(suggest(tree, HOME, NOW)["groups"], [])

    def test_folder_with_a_version_number_is_not_a_document(self):
        self.assertEqual(self.look((f"{HOME}/films v1.2/old.mov", 200, 900))[LOOK], [("old.mov", 200)])

    def test_android_studio_is_kept_apart_from_other_google_caches(self):
        google = f"{HOME}/Library/Caches/Google"
        chrome = (f"{google}/Chrome/x", 30, 0)
        self.assertEqual(self.look(chrome)[TEMPORARY], [("Google Chrome and other Google apps", 30)])
        found = self.look(chrome, (f"{google}/AndroidStudio2025.1/LocalHistory/x", 50, 0))
        self.assertEqual((found[TEMPORARY], found[DEVELOPER]), ([("Google Chrome", 30)], [("AndroidStudio2025.1", 50)]))

    def test_homebrew_advice_mentions_old_versions(self):
        self.look((f"{HOME}/Library/Caches/Homebrew/a", 50, 0))
        self.assertIn("Old versions", self.answer["groups"][0]["items"][0]["after"])

    def test_unreadable_parts_of_a_suggestion_are_named(self):
        caches = f"{HOME}/Library/Caches"
        self.look(denied=[f"{HOME}/.Trash/a", f"{HOME}/.Trash/b/c", f"{caches}/com.apple.Safari", f"{caches}/Homebrew"])
        self.assertEqual(self.answer["unchecked"], ["Homebrew downloads", "part of Trash", "Safari"])

    def test_unreadable_parts_of_macos_are_named_once(self):
        caches = f"{HOME}/Library/Caches"
        self.look(denied=[f"{caches}/com.apple.bird", f"{caches}/CloudKit", f"{caches}/com.apple.homed/deep"])
        self.assertEqual(self.answer["unchecked"], ["parts of macOS"])

    def test_unreadable_personal_folders_are_named(self):
        self.look(denied=[f"{HOME}/Downloads", f"{HOME}/Documents", f"{HOME}/.hidden", f"{HOME}/Library/Mail"])
        self.assertEqual(self.answer["unchecked"], ["Downloads", "Documents"])
        self.look(denied=[f"{HOME}/{index}" for index in range(MOST_UNCHECKED + 2)])
        self.assertEqual(len(self.answer["unchecked"]), MOST_UNCHECKED + 1)
        self.assertEqual(self.answer["unchecked"][-1], "2 more")

    def test_jetbrains_history_is_not_called_safe(self):
        found = self.look((f"{HOME}/Library/Caches/JetBrains/PyCharm/LocalHistory/x", 50, 0))
        self.assertEqual(found[DEVELOPER], [("JetBrains caches", 50)])
        item = self.answer["groups"][0]["items"][0]
        self.assertEqual(item["safety"], CHECK)
        self.assertIn("do not delete the folder", item["after"])

    def test_virtual_machines_are_not_installers(self):
        files = [(f"{HOME}/Downloads/x.{ending}", 20, 90) for ending in ("qcow2", "vmdk", "vdi", "sparseimage", "jar")]
        self.assertEqual(self.look(*files), NOTHING)
        self.assertEqual(self.look((f"{HOME}/Downloads/X.DMG", 20, 90))[DOWNLOAD], [("X.DMG", 20)])

    def test_scans_inside_installed_packages(self):
        for path in ("node_modules", "node_modules/a", "venv/lib", "env/lib/site-packages"):
            with self.subTest(path=path):
                path = f"{HOME}/app/{path}"
                files = [(f"{path}/{name}/big.zip", 200, 900) for name in "ab"]
                self.assertEqual(self.look(*files, path=path), NOTHING)

    def test_paths_typed_in_another_way(self):
        for path in ("/users/ME/downloads", "/System/Volumes/Data/Users/me/Downloads", "/system/volumes/data/users/me/downloads"):
            with self.subTest(path=path):
                self.assertEqual(self.look((f"{path}/old.dmg", 20, 90), path=path)[DOWNLOAD], [("old.dmg", 20)])
        found = self.look(("/users/me/Library/Caches/app/x", 20, 0), ("/users/me/old.mov", 200, 900), path="/users/me")
        self.assertEqual((found[TEMPORARY], found[LOOK]), ([("app", 20)], [("old.mov", 200)]))

    def test_system_names_deeper_on_a_drive_are_personal(self):
        for name in ("private", "bin", "System", "Library"):
            with self.subTest(name=name):
                old = (f"/Volumes/USB/films/{name}/old.mov", 200, 900)
                self.assertEqual(self.look(old, path="/Volumes/USB")[LOOK], [("old.mov", 200)])
        for top in ("/Volumes/USB/Users/me", "/Volumes/USB/copy", f"{HOME}/copy"):
            with self.subTest(top=top):
                files = (f"{top}/Library/old.mov", 200, 900), (f"{top}/Library/Preferences/x", 0, 0)
                self.assertEqual(self.look(*files, path="/")[LOOK], [])

    def test_commands_never_contain_names_from_the_disk(self):
        odd = "$(rm -rf x)"
        self.look(
            (f"{HOME}/{odd}/package.json", 0, 0), (f"{HOME}/{odd}/node_modules/a", 50, 0),
            (f"{HOME}/Library/Caches/{odd}/a", 50, 0), (f"{HOME}/{odd}.mov", 200, 900),
        )
        items = [item for group in self.answer["groups"] for item in group["items"]]
        self.assertEqual(len(items), 3)
        self.assertEqual({item["command"] for item in items}, {None})

    def test_app_names_are_readable(self):
        for folder, name in (
            ("com.spotify.client", "Spotify"), ("com.apple.Safari", "Safari"), ("com.microsoft.VSCode", "Visual Studio Code"),
            ("com.microsoft.VSCode.ShipIt", "Updates for Visual Studio Code"), ("antigravity-updater", "Updates for Antigravity"),
            ("com.google.Chrome.canary", "Chrome canary"), ("org.videolan.vlc", "Vlc"),
            ("com.apple.bird", "Part of macOS (bird)"), ("CloudKit", "Part of macOS (CloudKit)"),
            ("Raspberry Pi", "Raspberry Pi"), ("mbuseragent", "mbuseragent"),
            # Odd names must not break anything or end up empty.
            ("com.", "com."), ("com.x", "X"), ("com.x.my-app", "My app"), ("com.app.app", "App"), (".ShipIt", ".ShipIt"), ("com.x..", "X"), ("ß", "ß"),
        ):
            with self.subTest(folder=folder):
                self.assertEqual(_app_name(folder), name)

    def test_caches_go_to_the_right_people(self):
        for folder, group, safety in (
            ("com.spotify.client", TEMPORARY, SAFE), ("com.apple.bird", TEMPORARY, CHECK), ("pylint", DEVELOPER, SAFE),
            ("com.apple.dt.Xcode", DEVELOPER, SAFE), ("ms-playwright-go", DEVELOPER, SAFE),
        ):
            with self.subTest(folder=folder):
                advice = _cache_advice(folder)
                self.assertEqual((advice.group, advice.safety), (group, safety))

    def test_every_suggestion_is_explained_in_plain_words(self):
        technical = re.compile(r"cache|terminal|command|package|folder’s|~|/", re.IGNORECASE)
        self.look(
            *((f"{HOME}/{path}/x", 20, 0) for path in KNOWN), (f"{HOME}/Library/Caches/com.spotify.client/x", 20, 0),
            (f"{HOME}/Library/Caches/com.apple.bird/x", 20, 0), (f"{HOME}/Library/Caches/com.a.b.ShipIt/x", 20, 0),
            (f"{HOME}/Downloads/old.dmg", 20, 90), (f"{HOME}/old.mov", 200, 900), (f"{HOME}/a/old.mov", 200, 900),
        )
        self.assertEqual([group["title"] for group in self.answer["groups"]], [title for title, _, _ in GROUPS])
        for group in self.answer["groups"]:
            developer = group["title"] == GROUPS[DEVELOPER][0]
            self.assertEqual(group["closed"], developer)
            for item in group["items"]:
                with self.subTest(name=item["name"]):
                    self.assertIn(item["safety"], (SAFE, CHECK, FINAL))
                    self.assertTrue(item["what"] and item["after"] and item["steps"])
                    if not developer:
                        self.assertIsNone(item["command"])
                        words = " ".join((group["title"], group["about"], item["name"], item["what"], item["after"], *item["steps"]))
                        self.assertNotRegex(words, technical)

    def test_drives_are_not_promised_a_trash(self):
        home, drive = (f"{HOME}/old.mov", 200, 900), ("/Volumes/NAS/films/old.mov", 200, 900)
        for files, warned in (((home,), False), ((drive,), True), ((home, drive), True),
                              ((home, (f"{HOME}/a/old.mov", 200, 900)), False)):
            with self.subTest(files=files):
                self.look(*files, path="/")
                last = self.answer["groups"][-1]["items"]  # the duplicates, if there are any
                self.assertEqual(["network drive" in item["after"] for item in last], [warned])
                for item in self.answer["groups"][0]["items"]:
                    on_drive = item["places"][0]["path"].startswith("/Volumes/")
                    self.assertEqual("network drive" in item["after"], on_drive)

    def test_what_may_go_to_the_trash(self):
        caches = f"{HOME}/Library/Caches"
        self.look(
            (f"{HOME}/a/old.mov", 200, 900), ("/Volumes/USB/old.mov", 200, 900), (f"{HOME}/Downloads/x.dmg", 20, 90),
            (f"{caches}/com.spotify.client/x", 20, 0), (f"{caches}/com.apple.bird/x", 20, 0), (f"{caches}/pylint/x", 20, 0),
            (f"{HOME}/.Trash/x", 20, 0), (f"{HOME}/app/package.json", 0, 0), (f"{HOME}/app/node_modules/x", 20, 0), path="/",
        )
        places = [place for group in self.answer["groups"] for item in group["items"] for place in item["places"]]
        self.assertEqual([place["id"] for place in places], list(range(len(places))))
        self.assertEqual({place["path"] for place in places if place["trash"]},
                         {f"{HOME}/a/old.mov", f"{HOME}/Downloads/x.dmg", f"{caches}/com.spotify.client"})
        for group in self.answer["groups"]:
            for item in group["items"]:
                button = any("Move to Trash" in step for step in item["steps"])
                self.assertEqual(button, any(place["trash"] for place in item["places"]), item["name"])

    def test_single_files_know_their_copies(self):
        self.look((f"{HOME}/old.mov", 200, 900), (f"{HOME}/a/old (1).mov", 200, 3), (f"{HOME}/other.mov", 200, 900))
        items = {item["name"]: item["places"] for item in self.answer["groups"][0]["items"]}
        self.assertEqual([copy["path"] for copy in items["old.mov"][0]["copies"]], [f"{HOME}/a/old (1).mov"])
        self.assertEqual(items["other.mov"][0]["copies"], [])
        self.assertEqual([place["copies"] for place in self.answer["groups"][1]["items"][0]["places"]], [[], []])

    def test_locations_are_readable(self):
        for path, where in (
            (HOME, ["films", "old.mov"]), ("/users/ME", ["films", "old.mov"]),
            ("/System/Volumes/Data/Users/me", ["films", "old.mov"]), ("/Volumes/USB", ["USB", "films", "old.mov"]),
        ):
            with self.subTest(path=path):
                self.look((f"{path}/films/old.mov", 200, 900), path=path)
                self.assertEqual(self.answer["groups"][0]["items"][0]["places"][0]["where"], where)

    def test_long_groups_are_cut_but_fully_counted(self):
        self.look(*((f"{HOME}/{index}.mov", 100, 900) for index in range(MOST_ITEMS + 5)))
        group = self.answer["groups"][0]
        self.assertEqual((len(group["items"]), group["count"]), (MOST_ITEMS, MOST_ITEMS + 5))
        self.assertEqual(group["size"], (MOST_ITEMS + 5) * 100 * MB)

    def test_the_disk_is_not_touched(self):
        tree = build([(f"{HOME}/old.mov", 200, 900), (f"{HOME}/Library/Caches/a/b", 20, 0)])
        with mock.patch("os.stat") as stat, mock.patch("os.lstat") as lstat, \
                mock.patch("os.scandir") as scandir, mock.patch("builtins.open") as opened:
            suggest(tree, HOME, NOW)
        for call in (stat, lstat, scandir, opened):
            call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
