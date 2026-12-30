import shutil
import subprocess
import threading
import unittest
from unittest import mock

from diskspace import drives

MOUNTS = b"""\
/dev/disk3s3s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk3s1 on /System/Volumes/Data (apfs, local, journaled, nobrowse)
/dev/disk3s5 on /Volumes/Recovery (apfs, local, journaled, nobrowse)
//admin@nas._smb._tcp.local/Public on /Volumes/Public (smbfs, nodev, nosuid, mounted by me)
/dev/disk5s1 on /Volumes/My (old) disk on desk (exfat, local, nodev)
/dev/disk6s1 on /Volumes/a/b (exfat, local)
"""
USAGE = shutil._ntuple_diskusage(100, 60, 40)


class DrivesTest(unittest.TestCase):
    def look(self, output=MOUNTS, code=0, usage=lambda path: USAGE, name="Macintosh HD"):
        result = mock.Mock(returncode=code, stdout=output)
        with mock.patch.object(drives.subprocess, "run", return_value=result), \
                mock.patch.object(drives.shutil, "disk_usage", side_effect=usage), \
                mock.patch.object(drives, "_startup_name", return_value=name):
            return drives.list_drives()

    def test_only_what_finder_shows(self):
        found = self.look()
        self.assertEqual([(drive["name"], drive["path"], drive["network"]) for drive in found], [
            ("Macintosh HD", "/", False),
            ("My (old) disk on desk", "/Volumes/My (old) disk on desk", False),
            ("Public", "/Volumes/Public", True),
        ])
        self.assertEqual((found[0]["total"], found[0]["used"], found[0]["free"]), (100, 60, 40))

    def test_a_drive_that_does_not_answer(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def usage(path):
            if path == "/Volumes/Public":
                release.wait(10)
            elif path != "/":
                raise OSError
            return USAGE

        with mock.patch.object(drives, "PATIENCE", 0.2):
            found = self.look(usage=usage)
        self.assertEqual([drive["total"] for drive in found], [100, None, None])

    def test_no_list_of_mounts(self):
        self.assertEqual(self.look(code=1), [])
        for error in (OSError, subprocess.TimeoutExpired("mount", 2)):
            with mock.patch.object(drives.subprocess, "run", side_effect=error):
                self.assertEqual(drives.list_drives(), [])

    def test_used_space_only_of_a_whole_local_drive(self):
        result = mock.Mock(returncode=0, stdout=MOUNTS)
        with mock.patch.object(drives.subprocess, "run", return_value=result) as run, \
                mock.patch.object(drives.os.path, "ismount", side_effect=lambda path: path != "/Users"), \
                mock.patch.object(drives.shutil, "disk_usage", return_value=USAGE) as usage:
            self.assertIsNone(drives.used_space("/Users"))
            run.assert_not_called()
            self.assertEqual(drives.used_space("/"), 60)
            self.assertEqual(drives.used_space("/Volumes/My (old) disk on desk"), 60)
            usage.reset_mock()
            for path in ("/Volumes/Public", "/Volumes/Recovery"):
                self.assertIsNone(drives.used_space(path))
            usage.assert_not_called()
            usage.side_effect = OSError
            self.assertIsNone(drives.used_space("/"))

    def test_startup_name(self):
        with mock.patch.object(drives.os, "listdir", side_effect=OSError):
            self.assertEqual(drives._startup_name(), "This Mac")


if __name__ == "__main__":
    unittest.main()
