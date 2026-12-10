"""Serve the study pages to devices on the home network and keep one shared practice attempt.

Run on the Mac that hosts Nexo, not in Kubernetes. Every device opening
http://<this-mac>:8095/static/practice/index.html reads and saves the same attempt, stored in
.local/practice/project.json. Only loopback, private-network and Tailscale clients are answered.

    browser A ─GET─┐                      ┌─ project.json (revision r1)
    browser B ─PUT {expected: r1}─▶ lock ─┤  matches r1 → write, return r2
    browser A ─PUT {expected: r1}─▶ lock ─┘  stale → 409, A reloads; nothing is overwritten
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import posixpath
import re
import tempfile
import threading
import uuid
from datetime import date
from functools import partial
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlencode, urlsplit, parse_qs
try:
    from .tutor import TutorStore, PROVIDERS, run_provider
    from .design_review import ReviewStore
    from .question_bank_search import DrawingSearch
    from .drawing_reader import render_drawing
    from .drawing_snapshot import SCENE_KINDS, drawing_image, drawing_snapshot
except ImportError:
    from tutor import TutorStore, PROVIDERS, run_provider
    from design_review import ReviewStore
    from question_bank_search import DrawingSearch
    from drawing_reader import render_drawing
    from drawing_snapshot import SCENE_KINDS, drawing_image, drawing_snapshot

ROOT = Path(__file__).resolve().parents[1]
PORT = 8095
API = "/static/practice/api/project"  # "api/project" relative to the practice page.
DRAWING_ARCHIVE_API = "/static/practice/api/drawing-archive"
DRAWING_SEARCH_API = "/static/practice/api/drawing-search"
DRAWING_READER = "/static/practice/drawing"
DRAWING_API = "/static/practice/api/drawing"
DRAWING_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
MAX_BYTES = 64 * 1024 * 1024  # Pasted images are stored inline as data URLs.
TAILNET = ipaddress.ip_network("100.64.0.0/10")  # Tailscale addresses; not "private" to Python.


def drawing_query(query: str) -> dict[str, str]:
    values = parse_qs(query, keep_blank_values=True, max_num_fields=12)
    if any(len(value) != 1 for value in values.values()):
        raise ValueError("Use one value for each drawing-link parameter.")
    params = {key: value[0] for key, value in values.items()}
    if not DRAWING_ID.fullmatch(params.get("drawingId", "")):
        raise ValueError("A valid drawing ID is required.")
    checkpoint = params.get("checkpointId")
    kind = params.get("scene")
    if checkpoint is not None and not 1 <= len(checkpoint) <= 100:
        raise ValueError("Invalid checkpoint ID.")
    if kind is not None and (kind not in SCENE_KINDS or not checkpoint):
        raise ValueError("Choose a checkpoint for the requested scene kind.")
    return params


class Conflict(Exception):
    pass


def write_json_atomically(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.")
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(value, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


class ProjectStore:
    """One JSON file holding {revision, project}; the revision check and write share one lock."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def load(self) -> dict | None:
        with self.lock:
            return self._read()

    def _read(self) -> dict | None:
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return None

    def save(self, project: dict, expected: str | None) -> str:
        with self.lock:
            saved = self._read()
            if (saved["revision"] if saved else None) != expected:
                raise Conflict
            if saved and saved["project"].get("schemaVersion") == 2 and project.get("schemaVersion") != 2:
                raise ValueError("Reload this app to use Practice Problems before saving.")
            revision = str(uuid.uuid4())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if saved:
                backup = self.path.parent / "backups" / f"{date.today().isoformat()}.json"
                backup.parent.mkdir(exist_ok=True)
                try:
                    with backup.open("x") as handle:
                        json.dump(saved, handle)
                except FileExistsError:
                    pass
            # Write a temporary file, then rename it, so a crash never leaves half a project.
            write_json_atomically(self.path, {"revision": revision, "project": project})
            return revision


class DrawingArchive:
    """Store visibility separately so saving a drawing cannot revert its archive status."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def _read(self) -> set[str]:
        try:
            saved = json.loads(self.path.read_text())
        except FileNotFoundError:
            return set()
        if not isinstance(saved, list) or any(not isinstance(ident, str) or not DRAWING_ID.fullmatch(ident) for ident in saved):
            raise ValueError("Invalid drawing archive.")
        return set(saved)

    def list_ids(self) -> list[str]:
        with self.lock:
            return sorted(self._read())

    def set_archived(self, ident: str, archived: bool) -> list[str]:
        with self.lock:
            ids = self._read()
            if archived == (ident in ids):
                return sorted(ids)
            if archived:
                ids.add(ident)
            else:
                ids.discard(ident)
            ordered = sorted(ids)
            write_json_atomically(self.path, ordered)
            return ordered


def parse_save(body: bytes) -> tuple[dict, str | None]:
    """Check the envelope only; the practice page validates the project itself on load."""
    payload = json.loads(body)
    if not isinstance(payload, dict) or set(payload) != {"expected_revision", "project"}:
        raise ValueError("Expected expected_revision and project.")
    expected, project = payload["expected_revision"], payload["project"]
    if expected is not None and (not isinstance(expected, str) or not expected):
        raise ValueError("expected_revision must be a revision string or null.")
    if not isinstance(project, dict) or not {"attempt", "draft", "files"} <= set(project):
        raise ValueError("project must contain attempt, draft and files.")
    return project, expected


def private_client(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip in TAILNET


class PracticeHandler(SimpleHTTPRequestHandler):
    store: ProjectStore
    drawing_archive: DrawingArchive
    drawing_search: DrawingSearch
    tutor: TutorStore
    review: ReviewStore

    def reply(self, status: int, payload: dict | None = None) -> None:
        body = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        # The page reads this header to know it should save here instead of in the browser.
        self.send_header("X-Nexo-Practice-Store", "host")
        self.send_header("Cache-Control", "no-store")
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def allowed(self) -> bool:
        if private_client(self.client_address[0]):
            return True
        self.send_error(403, "Only devices on this network can use practice.")
        return False

    def static_path(self) -> str | None:
        """The page path below /static/, decoded and normalized, or None for anything else."""
        path = posixpath.normpath(unquote(urlsplit(self.path).path))
        return path.removeprefix("/static") if path.startswith("/static/") else None

    def static(self) -> bool:
        return self.static_path() is not None and self.path != API

    def translate_path(self, path: str) -> str:
        # The served directory is static/ itself, so a decoded ".." has nowhere outside to reach.
        return super().translate_path(self.static_path() or "/missing")

    def send_head(self):
        """Advertise the readable page on existing saved-drawing editor links."""
        url = urlsplit(self.path)
        if url.path != '/static/practice/index.html' or not url.query:
            return super().send_head()
        try:
            params = drawing_query(url.query)
            if params.get('new') == '1':
                return super().send_head()
            body = Path(self.translate_path(self.path)).read_bytes()
        except (OSError, ValueError):
            return super().send_head()
        source = {key: params[key] for key in ('drawingId', 'problemId', 'checkpointId', 'scene') if key in params}
        reader = './drawing?' + urlencode(source)
        href = escape(reader, quote=True)
        metadata = f'<link rel="alternate" type="text/html" title="Drawing contents" href="{href}">'
        fallback = f'<noscript><p><a href="{href}">Drawing contents</a></p></noscript>'
        body = body.replace(b'</head>', metadata.encode() + b'</head>', 1)
        body = body.replace(b'</body>', fallback.encode() + b'</body>', 1)
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Link', f'<{reader}>; rel="alternate"; type="text/html"; title="Drawing contents"')
        self.end_headers()
        return BytesIO(body)

    def read_drawing(self, path: str, query: str) -> None:
        try:
            params = drawing_query(query)
            ident = params["drawingId"]
            checkpoint = params.get("checkpointId")
            kind = params.get("scene")
            image_request = path == DRAWING_API and params.get("format") == "image"
            file_id = params.get("fileId", "")
            if image_request and not 1 <= len(file_id) <= 1024:
                raise ValueError("A valid image ID is required.")
            if not image_request and ("format" in params or "fileId" in params):
                raise ValueError("Invalid drawing response format.")
        except ValueError as error:
            self.reply(400, {"error": str(error)})
            return

        try:
            snapshot = drawing_snapshot(self.store.load(), ident, checkpoint, kind)
        except (ValueError, OSError, KeyError, TypeError):
            self.reply(503, {"error": "The saved drawing could not be read."})
            return
        if snapshot is None:
            self.reply(404, {"error": "The requested drawing or scene could not be found."})
            return
        if image_request:
            image = drawing_image(snapshot, file_id)
            if image is None:
                self.reply(404, {"error": "The requested image was not found in this scene."})
                return
            content_type, body = image
        elif path == DRAWING_API:
            self.reply(200, snapshot)
            return
        else:
            source = {"drawingId": ident}
            if "problemId" in snapshot:
                source["problemId"] = snapshot["problemId"]
            if checkpoint:
                source["checkpointId"] = checkpoint
            if kind:
                source["scene"] = kind
            editor_href = "./index.html?" + urlencode(source)
            data_href = "./api/drawing?" + urlencode(source)

            def image_href(referenced_file_id: str) -> str:
                return data_href + "&" + urlencode({"format": "image", "fileId": referenced_file_id})

            content_type = "text/html; charset=utf-8"
            body = render_drawing(snapshot, editor_href, data_href, image_href).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if image_request:
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        else:
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; base-uri 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        if not self.allowed():
            return
        url = urlsplit(self.path)
        if url.path in (DRAWING_READER, DRAWING_API):
            self.read_drawing(url.path, url.query)
            return
        if url.path == DRAWING_SEARCH_API:
            query = parse_qs(url.query).get("q", [""])[0]
            if len(query) > 1000:
                self.reply(400, {"error": "Search terms must be at most 1,000 characters."})
                return
            try:
                self.reply(200, self.drawing_search.search(query))
            except (ValueError, OSError):
                self.reply(503, {"error": "The linked sources could not be searched. Try again."})
        elif self.path == DRAWING_ARCHIVE_API:
            try:
                archived_ids = self.drawing_archive.list_ids()
            except (ValueError, OSError):
                self.reply(503, {"error": "The drawing archive could not open. Try again."})
            else:
                self.reply(200, {"archivedDrawingIds": archived_ids})
        elif urlsplit(self.path).path == '/static/practice/api/review':
            try:
                query = parse_qs(urlsplit(self.path).query)
                self.reply(200, self.review.public(summary=query.get('summary') == ['1']))
            except (ValueError, OSError):
                self.reply(503, {'error': 'The review library could not open. Try again.'})
        elif urlsplit(self.path).path == "/static/practice/api/tutor":
            try:
                ident = parse_qs(urlsplit(self.path).query).get("id", [""])[0]
                self.reply(200, self.tutor.public(ident))
            except ValueError as error:
                self.reply(400, {"error": str(error)})
        elif urlsplit(self.path).path.startswith("/static/practice/api/tutor/image/"):
            ident = urlsplit(self.path).path.rsplit("/", 1)[-1]
            if len(ident) != 32 or any(c not in "0123456789abcdef" for c in ident):
                self.reply(400, {"error": "Invalid image ID."}); return
            path = self.tutor.root / (ident + ".png")
            if not path.is_file():
                self.reply(404, {"error": "Image not found."}); return
            data = path.read_bytes()
            self.send_response(200); self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        elif self.path == API:
            saved = self.store.load()
            if saved:
                self.reply(200, saved)
            else:
                self.reply(204)
        elif self.static():
            super().do_GET()
        else:
            self.send_response(302)
            self.send_header("Location", "/static/practice/index.html")
            self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        if not self.allowed():
            return
        url = urlsplit(self.path)
        if url.path in (DRAWING_READER, DRAWING_API):
            self.read_drawing(url.path, url.query)
        elif self.static():
            super().do_HEAD()
        else:
            self.send_error(405)

    def do_POST(self):
        if not self.allowed(): return
        refresh = '/static/practice/api/review/refresh'
        rate = '/static/practice/api/review/rate'
        refine = '/static/practice/api/review/refine'
        if self.path not in ["/static/practice/api/tutor/ask", "/static/practice/api/tutor/cancel", refresh, rate, refine]:
            self.reply(404, {"error": "Unknown action."}); return
        if self.headers.get("X-Nexo-Practice") != "1" or self.headers.get_content_type() != "application/json":
            self.reply(403, {"error": "Missing request headers."}); return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 12_000_000: raise ValueError("Request too large.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict): raise ValueError("Expected an object.")
            if self.path == refresh:
                result = self.review.refresh()
            elif self.path == rate:
                result = self.review.rate(payload)
            elif self.path == refine:
                result = self.review.refine()
            else:
                result = self.tutor.cancel(payload.get("id")) if self.path.endswith("/cancel") else self.tutor.ask(payload)
            self.reply(200, result)
        except (ValueError, TypeError) as error:
            self.reply(400, {"error": str(error)})
        except OSError:
            self.reply(503, {"error": "Host could not save the conversation."})

    def do_PUT(self) -> None:  # noqa: N802
        if not self.allowed():
            return
        archive_request = self.path.startswith(f"{DRAWING_ARCHIVE_API}/")
        if self.path != API and not archive_request:
            self.send_error(405)
            return
        # A custom header and JSON type force a CORS preflight, which this server never approves,
        # so another website open in a LAN browser cannot overwrite the attempt.
        if self.headers.get("X-Nexo-Practice") != "1" or self.headers.get_content_type() != (
            "application/json"
        ):
            self.reply(403, {"error": "Missing practice request headers."})
            return
        if archive_request:
            self.update_drawing_archive(self.path.removeprefix(f"{DRAWING_ARCHIVE_API}/"))
            return
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BYTES:
            self.reply(413, {"error": "The practice project is empty or too large."})
            return
        try:
            project, expected = parse_save(self.rfile.read(length))
            revision = self.store.save(project, expected)
        except Conflict:
            self.reply(409, {"error": "This attempt changed on another device or tab."})
        except ValueError as error:
            self.reply(400, {"error": str(error)})
        except OSError:
            self.reply(503, {"error": "The Mac could not save the attempt. Retry."})
        else:
            self.reply(200, {"revision": revision})

    def update_drawing_archive(self, ident: str) -> None:
        try:
            if not DRAWING_ID.fullmatch(ident):
                raise ValueError("Invalid drawing ID.")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 1024:
                raise ValueError("Invalid drawing archive request size.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or set(body) != {"archived"} or not isinstance(body["archived"], bool):
                raise ValueError("Expected an archived boolean.")
        except ValueError as error:
            self.reply(400, {"error": str(error)})
            return
        try:
            archived_ids = self.drawing_archive.set_archived(ident, body["archived"])
        except (ValueError, OSError):
            self.reply(503, {"error": "The Mac could not update the drawing archive. Try again."})
        else:
            self.reply(200, {"archivedDrawingIds": archived_ids})

    def end_headers(self) -> None:
        static_path = self.static_path()
        if static_path and (static_path.endswith('.html') or Path(self.translate_path(self.path)).is_dir()):
            # HTML must revalidate so older tabs do not keep references to removed build hashes.
            self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        if urlsplit(self.path).path not in (API, DRAWING_SEARCH_API) and not self.path.startswith('/static/practice/api/review'):
            super().log_message(format, *args)


def server(
    root: Path, host: str, port: int, data_dir: Path | None = None, *,
    public_origins: tuple[str, ...] = (), codex_home: Path | None = None,
) -> ThreadingHTTPServer:
    data = data_dir if data_dir is not None else root / ".local"
    store = ProjectStore(data / "practice/project.json")
    saved = store.load()
    if saved:
        entries = [saved["project"], *saved["project"].get("past", [])]
        changed = False
        for number, entry in enumerate(reversed(entries), 1):
            if not entry.get("attemptNumber"):
                entry["attemptNumber"] = number
                changed = True
            if not entry["draft"].get("id"):
                entry["draft"]["id"] = uuid.uuid4().hex
                changed = True
            for chapter in entry["attempt"]["chapters"]:
                if not chapter.get("id"):
                    chapter["id"] = uuid.uuid4().hex
                    changed = True
            if not entry.get("drawingId"):
                entry["drawingId"] = uuid.uuid4().hex
                changed = True
        if changed: store.save(saved["project"], saved["revision"])
    handler = partial(PracticeHandler, directory=str(root / "dist"))
    PracticeHandler.store = store
    PracticeHandler.drawing_archive = DrawingArchive(data / "practice/drawing-archive.json")
    PracticeHandler.drawing_search = DrawingSearch(
        store.load, data, codex_home or Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")), public_origins,
    )
    PracticeHandler.tutor = TutorStore(data / "tutor")
    PracticeHandler.review = ReviewStore(data / "review.sqlite", store, PracticeHandler.tutor, refiner=run_provider)
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="0.0.0.0", help="Interface to listen on.")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    httpd = server(ROOT, args.host, args.port)
    page = f"http://<this-mac>:{args.port}/static/practice/index.html"
    print(f"System Design Practice: {page} (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
