"""The local web server: the page, the questions it can ask, and the few things it can do."""

import hmac
import json
import os
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .actions import ActionError, LastCopy, move_to_trash, show_in_finder
from .drives import list_drives
from .filetypes import TYPES
from .scanner import ScanError, Scanner
from .search import FILES, FOLDERS, find
from .suggestions import find_place, mark_moved, suggest

STATIC = Path(__file__).parent / "static"
PAGES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
MAX_BODY = 64 * 1024
KINDS = {FILES: FILES, FOLDERS: FOLDERS, **{str(number): number for number in range(len(TYPES))}}
YEARS = {"0": 0, "1": 1, "2": 2, "5": 5}
LONGEST_SEARCH = 200
PICK_SCRIPT = ("activate", 'POSIX path of (choose folder with prompt "Choose a folder to measure")')


class PickError(Exception):
    pass


def pick_folder():
    """Show the Mac's folder dialog. Returns None if it is cancelled."""
    command = ["/usr/bin/osascript"]
    for line in PICK_SCRIPT:
        command += ["-e", line]
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except OSError:
        raise PickError("The folder dialog could not be opened. Type the path instead.") from None
    if result.returncode == 0:
        return result.stdout.removesuffix("\n")
    if "-128" in result.stderr:
        return None
    raise PickError("The folder dialog could not be opened. Type the path instead.")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.scanner = Scanner()
        self.token = secrets.token_urlsafe(24)
        self.dialog = threading.Lock()
        self.trash = threading.Lock()  # one at a time, or two copies could each count on the other
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}
        # After "#" so that the token is never sent as part of a page address.
        self.url = f"http://127.0.0.1:{self.server_port}/#{self.token}"


def create_server(port=0):
    return Server(port)


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    timeout = 60

    def do_GET(self):
        url = urlsplit(self.path)
        if not self._host_is_ours():
            return
        if url.path in PAGES:
            name, kind = PAGES[url.path]
            self._send(200, (STATIC / name).read_bytes(), f"{kind}; charset=utf-8")
        elif not self._has_token():
            return
        elif url.path == "/api/status":
            self._json(200, self.server.scanner.status())
        elif url.path == "/api/drives":
            self._json(200, {"drives": list_drives()})
        elif url.path == "/api/folder":
            self._folder(parse_qs(url.query))
        elif url.path == "/api/find":
            self._search(parse_qs(url.query))
        elif url.path == "/api/suggestions":
            self._suggestions(parse_qs(url.query))
        else:
            self._error(404, "Not found.")

    def do_POST(self):
        self.close_connection = True  # an unread body must not become the next request
        if not self._host_is_ours() or not self._has_token():
            return
        if self.path == "/api/pick":
            self._pick()
        elif self.path == "/api/scan":
            self._scan()
        elif self.path == "/api/reveal":
            self._reveal()
        elif self.path == "/api/show":
            self._act(self._show)
        elif self.path == "/api/trash":
            self._act(self._trash)
        elif self.path == "/api/cancel":
            self.server.scanner.cancel()
            self._json(200, {})
        else:
            self._error(404, "Not found.")

    def _pick(self):
        if not self.server.dialog.acquire(blocking=False):
            self._error(409, "The folder dialog is already open. It may be behind this window.")
            return
        try:
            self._json(200, {"path": pick_folder()})
        except PickError as error:
            self._error(500, str(error))
        finally:
            self.server.dialog.release()

    def _scan(self):
        try:
            path = self._body()["path"]
            if not isinstance(path, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self._error(400, "That request could not be read.")
            return
        try:
            self.server.scanner.start(path)
        except ScanError as error:
            self._error(400, str(error))
        else:
            self._json(200, {})

    def _reveal(self):
        """Select a folder of the scan, or a file in it, in Finder. The page never sends a path."""
        try:
            body = self._body()
            scan, number, name = body["scan"], body["folder"], body.get("name")
            if type(scan) is not int or type(number) is not int or not isinstance(name, str | None):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            self._error(400, "That request could not be read.")
            return
        tree = self.server.scanner.tree
        folder = tree.folders[number] if tree and tree.scan_id == scan and 0 <= number < len(tree.folders) else None
        if not folder or (name is not None and name not in folder.names):
            self._error(404, "That item is not in the latest scan.")
            return
        path = tree.path_of(folder)
        try:
            show_in_finder(path if name is None else os.path.join(path, name))
        except ActionError as error:
            self._error(409, str(error))
        else:
            self._json(200, {})

    def _act(self, action):
        """Do something with one place of a suggestion. The page sends its id, never a path."""
        try:
            body = self._body()
            scan, number = body["scan"], body["place"]
            if type(scan) is not int or type(number) is not int:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self._error(400, "That request could not be read.")
            return
        tree = self.server.scanner.tree
        found = tree and tree.scan_id == scan and tree.suggestions and find_place(tree.suggestions, number)
        if not found:
            self._error(404, "That suggestion is not in the latest scan.")
            return
        try:
            action(tree, *found, body)
        except LastCopy as error:
            self._json(409, {"error": str(error), "lastCopy": True})
        except ActionError as error:
            self._error(409, str(error))
        else:
            self._json(200, {})

    def _show(self, tree, item, place, body):
        show_in_finder(place["path"])

    def _trash(self, tree, item, place, body):
        with self.server.trash:
            move_to_trash(item, place, last_copy=body.get("lastCopy") is True)
            mark_moved(tree.suggestions, place["path"])

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= MAX_BODY:
            raise ValueError
        return json.loads(self.rfile.read(length))

    def _folder(self, query):
        found = self._find(query, "id")
        if found:
            tree, folder = found
            self._json(200, tree.describe(folder))

    def _search(self, query):
        found = self._find(query)
        if not found:
            return
        words = query.get("q", [""])[0]
        kind = KINDS.get(query.get("kind", [FILES])[0])
        years = YEARS.get(query.get("years", ["0"])[0])
        if kind is None or years is None or len(words) > LONGEST_SEARCH:
            self._error(400, "That request could not be read.")
            return
        before = time.time() - years * 365 * 24 * 60 * 60 if years else None
        self._json(200, find(found[0], words, kind, before))

    def _suggestions(self, query):
        found = self._find(query)
        if found:
            tree, _ = found
            if tree.suggestions is None:
                tree.suggestions = suggest(tree)
            self._json(200, tree.suggestions)

    def _find(self, query, folder_key=None):
        """The tree and folder id a request is about, or None after sending an error."""
        tree = self.server.scanner.tree
        try:
            scan = int(query["scan"][0])
            folder = int(query[folder_key][0]) if folder_key else 0
        except (KeyError, ValueError):
            self._error(400, "That request could not be read.")
            return None
        if not tree or tree.scan_id != scan or not 0 <= folder < len(tree.folders):
            self._error(404, "That folder is not in the latest scan.")
            return None
        return tree, folder

    def _host_is_ours(self):
        # Stops another website from reaching us through a name it controls.
        if self.headers.get("Host") in self.server.hosts:
            return True
        self._error(403, "Forbidden.")
        return False

    def _has_token(self):
        sent = self.headers.get("X-Token", "").encode()
        if hmac.compare_digest(sent, self.server.token.encode()):
            return True
        self._error(403, "Open DiskSpace with the address shown in the terminal.")
        return False

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _json(self, status, value):
        self._send(status, json.dumps(value).encode(), "application/json")

    def _send(self, status, body, kind):
        try:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            )
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # the page was closed

    def log_message(self, *args):
        pass
