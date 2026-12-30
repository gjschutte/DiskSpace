import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from diskspace import actions, suggestions
from diskspace import server as server_module
from diskspace.server import create_server


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server = create_server()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "in").mkdir()
        (self.root / "in" / "a.txt").write_text("hello")

    def ask(self, method, path, body=None, **headers):
        headers = {"X-Token": self.server.token, **{k.replace("_", "-"): v for k, v in headers.items()}}
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        return response.status, response.read()

    def test_scan_then_browse(self):
        self.assertEqual(self.ask("POST", "/api/scan", {"path": str(self.root)})[0], 200)
        self.server.scanner.wait(10)
        status = json.loads(self.ask("GET", "/api/status")[1])
        self.assertEqual(status["state"], "done")
        code, body = self.ask("GET", f"/api/folder?scan={status['scan']}&id=0")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["items"][0]["name"], "in")
        for query in ("scan=99&id=0", f"scan={status['scan']}&id=99", f"scan={status['scan']}&id=-1"):
            self.assertEqual(self.ask("GET", f"/api/folder?{query}")[0], 404)
        self.assertEqual(self.ask("GET", "/api/folder?id=x")[0], 400)

    def test_drives(self):
        drives = [{"name": "Disk", "path": "/"}]
        with mock.patch.object(server_module, "list_drives", return_value=drives):
            code, body = self.ask("GET", "/api/drives")
        self.assertEqual((code, json.loads(body)), (200, {"drives": drives}))

    def test_suggestions(self):
        self.assertEqual(self.ask("GET", "/api/suggestions?scan=1")[0], 404)
        self.ask("POST", "/api/scan", {"path": str(self.root)})
        self.server.scanner.wait(10)
        scan = self.server.scanner.tree.scan_id
        with mock.patch.object(server_module, "suggest", wraps=server_module.suggest) as suggest:
            for _ in range(2):
                code, body = self.ask("GET", f"/api/suggestions?scan={scan}")
                self.assertEqual((code, json.loads(body)["groups"]), (200, []))
        suggest.assert_called_once()
        self.assertEqual(self.ask("GET", "/api/suggestions?scan=99")[0], 404)
        for query in ("", "?scan=x"):
            self.assertEqual(self.ask("GET", f"/api/suggestions{query}")[0], 400)

    def test_find(self):
        self.assertEqual(self.ask("GET", "/api/find?scan=1")[0], 404)
        self.ask("POST", "/api/scan", {"path": str(self.root)})
        self.server.scanner.wait(10)
        scan = self.server.scanner.tree.scan_id
        for query, names in (("", ["a.txt"]), ("&q=A.T&kind=3&years=0", ["a.txt"]), ("&q=%C3%A9", []),
                             ("&kind=0", []), ("&years=1", []), ("&kind=folders&q=i", ["in"])):
            code, body = self.ask("GET", f"/api/find?scan={scan}{query}")
            self.assertEqual((code, [item["name"] for item in json.loads(body)["items"]]), (200, names), query)
        for query in ("&kind=99", "&kind=x", "&years=3", "&q=" + "x" * 201):
            self.assertEqual(self.ask("GET", f"/api/find?scan={scan}{query}")[0], 400, query)
        self.assertEqual(self.ask("GET", f"/api/find?scan={scan + 1}")[0], 404)

    def test_reveal(self):
        self.assertEqual(self.ask("POST", "/api/reveal", {"scan": 1, "folder": 0})[0], 404)
        self.ask("POST", "/api/scan", {"path": str(self.root)})
        self.server.scanner.wait(10)
        tree = self.server.scanner.tree
        scan, inside = tree.scan_id, tree.folders[0].folders[0].id
        folder = self.root.resolve() / "in"
        with mock.patch.object(actions, "_run", return_value=True) as run:
            for body, path in (({"folder": inside}, folder), ({"folder": inside, "name": "a.txt"}, folder / "a.txt")):
                self.assertEqual(self.ask("POST", "/api/reveal", {"scan": scan, **body})[0], 200)
                run.assert_called_once_with("/usr/bin/open", "-R", str(path))
                run.reset_mock()
            for body, code in (({"scan": scan + 1, "folder": 0}, 404), ({"scan": scan, "folder": 99}, 404),
                               ({"scan": scan, "folder": -1}, 404), ({"scan": scan, "folder": "0"}, 400),
                               ({"scan": scan, "folder": 0, "name": "in/a.txt"}, 404),
                               ({"scan": scan, "folder": inside, "name": "../in/a.txt"}, 404),
                               ({"scan": scan, "folder": inside, "name": ""}, 404),
                               ({"scan": scan, "folder": inside, "name": 3}, 400), ({"scan": scan}, 400), ([], 400)):
                self.assertEqual(self.ask("POST", "/api/reveal", body)[0], code, body)
            (folder / "a.txt").unlink()
            code, _ = self.ask("POST", "/api/reveal", {"scan": scan, "folder": inside, "name": "a.txt"})
            self.assertEqual(code, 409)
            run.assert_not_called()

    def test_move_to_trash(self):
        home = self.root.resolve()
        (home / "Downloads").mkdir()
        old = home / "Downloads" / "old.zip"
        copy = home / "in" / "old.zip"
        for path in (old, copy):
            path.write_bytes(b"x" * 20_000)
            os.utime(path, (1_000_000_000, 1_000_000_000))
        moved = []

        def run(*command):
            moved.append(command[-1])
            os.remove(command[-1])
            return True

        with mock.patch.dict(os.environ, HOME=str(home)), mock.patch.object(suggestions, "MIN_SIZE", 10_000), \
                mock.patch.object(actions, "_run", side_effect=run):
            self.ask("POST", "/api/scan", {"path": str(home)})
            self.server.scanner.wait(10)
            scan = self.server.scanner.tree.scan_id
            self.assertEqual(self.ask("POST", "/api/trash", {"scan": scan, "place": 0})[0], 404)  # nothing suggested yet

            def places():
                groups = json.loads(self.ask("GET", f"/api/suggestions?scan={scan}")[1])["groups"]
                return [place for group in groups for item in group["items"] for place in item["places"]]

            single = places()[0]
            pair = {place["path"]: place["id"] for place in places()[1:]}
            self.assertEqual((single["path"], set(pair)), (str(old), {str(old), str(copy)}))
            for body, code in (({"scan": scan + 1, "place": 0}, 404), ({"scan": scan, "place": 99}, 404),
                               ({"scan": scan, "place": -1}, 404), ({"scan": scan, "place": "0"}, 400),
                               ({"scan": scan, "path": str(old)}, 400), ([], 400)):
                self.assertEqual(self.ask("POST", "/api/trash", body)[0], code, body)
            self.assertEqual(moved, [])
            self.assertEqual(self.ask("POST", "/api/trash", {"scan": scan, "place": pair[str(old)]})[0], 200)
            self.assertEqual(moved, [str(old)])
            self.assertEqual([place["path"] for place in places() if place["moved"]], [str(old)] * 2)
            self.assertEqual(self.ask("POST", "/api/trash", {"scan": scan, "place": pair[str(copy)]})[0], 409)
            self.assertTrue(copy.exists())

            # The same file in another group: only after a second yes.
            old.write_bytes(copy.read_bytes())
            os.utime(old, (1_000_000_000, 1_000_000_000))
            os.remove(copy)
            code, body = self.ask("POST", "/api/trash", {"scan": scan, "place": single["id"]})
            self.assertEqual((code, json.loads(body)["lastCopy"]), (409, True))
            self.assertEqual(self.ask("POST", "/api/trash", {"scan": scan, "place": single["id"], "lastCopy": "yes"})[0], 409)
            self.assertTrue(old.exists())
            self.assertEqual(self.ask("POST", "/api/trash", {"scan": scan, "place": single["id"], "lastCopy": True})[0], 200)
            self.assertFalse(old.exists())

    def test_token_is_required(self):
        for method, path in (("GET", "/api/status"), ("GET", "/api/folder?scan=1&id=0"),
                             ("GET", "/api/suggestions?scan=1"), ("GET", "/api/drives"), ("GET", "/api/find?scan=1"),
                             ("POST", "/api/show"), ("POST", "/api/reveal"), ("POST", "/api/trash"),
                             ("POST", "/api/scan"), ("POST", "/api/pick"), ("POST", "/api/cancel")):
            self.assertEqual(self.ask(method, path, X_Token="wrong")[0], 403, path)

    def test_foreign_host_is_refused(self):
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("GET", "/api/status", Host="evil.example")[0], 403)

    def test_page_does_not_reveal_the_token(self):
        code, body = self.ask("GET", "/", X_Token="")
        self.assertEqual(code, 200)
        self.assertNotIn(self.server.token.encode(), body)

    def test_only_known_addresses(self):
        self.assertEqual(self.ask("GET", "/../server.py")[0], 404)
        self.assertEqual(self.ask("POST", "/api/delete", {})[0], 404)
        self.assertEqual(self.ask("DELETE", "/api/folder")[0], 501)

    def test_bad_requests(self):
        for body in ({}, [], {"path": 3}, {"path": "nope"}, {"path": "/a\0b"}):
            self.assertEqual(self.ask("POST", "/api/scan", body)[0], 400, body)

    def test_pick(self):
        for code, out, err, expected in ((0, "/tmp/My Folder/\n", "", "/tmp/My Folder/"),
                                         (1, "", "User canceled. (-128)", None)):
            result = mock.Mock(returncode=code, stdout=out, stderr=err)
            with mock.patch.object(server_module.subprocess, "run", return_value=result):
                status, body = self.ask("POST", "/api/pick")
            self.assertEqual((status, json.loads(body)["path"]), (200, expected))


if __name__ == "__main__":
    unittest.main()
