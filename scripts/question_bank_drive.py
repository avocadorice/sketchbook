"""Resolve Google Drive links explicitly present in a Question Bank drawing."""

from collections import OrderedDict, deque
from email.message import Message
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from threading import Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
NATIVE_DOCUMENT = "application/vnd.google-apps.document"
FILE_ID = re.compile(r"[A-Za-z0-9_-]{3,200}")
TEXT_LIMIT = 128 * 1024
TIMEOUT = 4
MISSING = ("", "")
GOOGLE_LINK_HOSTS = {"docs.google.com", "drive.google.com"}
TITLE_CACHE_SECONDS = 600
CONTENT_CACHE_SECONDS = 300
MISS_CACHE_SECONDS = 60
MOUNT_SCAN_SECONDS = 20


class _ExportRedirect(HTTPRedirectHandler):
    """Only anonymous Google exports may redirect, and only to Google."""

    max_redirections = 3
    max_repeats = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        host = url.hostname or ""
        if (url.scheme == "https" and url.username is None and url.port is None
                and (host == "docs.google.com" or host.endswith(".googleusercontent.com"))):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


PUBLIC_EXPORT = build_opener(_ExportRedirect())
GOOGLE_API = build_opener(_NoRedirect())


def _request(opener, url, *, headers=None, data=None, limit=TEXT_LIMIT):
    with opener.open(Request(url, headers=headers or {}, data=data), timeout=TIMEOUT) as response:
        return response.headers, response.read(limit)


def _json_request(opener, url, *, headers=None, data=None):
    response_headers, body = _request(opener, url, headers=headers, data=data, limit=16 * 1024)
    if response_headers.get_content_type() != "application/json":
        return {}
    payload = json.loads(body)
    return payload if isinstance(payload, dict) else {}


def _title_from_export(headers):
    attachment = headers.get("Content-Disposition")
    if not attachment:
        return ""
    explicit = re.search(r"(?:^|;)\s*filename\*=UTF-8'[^']*'([^;]+)", attachment, re.IGNORECASE)
    if explicit:
        return Path(unquote(explicit[1].strip())).stem.strip()[:300]
    metadata = Message()
    metadata["Content-Disposition"] = attachment
    return Path(metadata.get_filename("") or "").stem.strip()[:300]


def _link_key(file_id, url):
    if not FILE_ID.fullmatch(file_id):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname not in GOOGLE_LINK_HOSTS
                or parts.username is not None or parts.port is not None):
            return None
        resource_key = parse_qs(parts.query, max_num_fields=32).get("resourcekey", [""])[0]
    except ValueError:
        return None
    return file_id, resource_key if FILE_ID.fullmatch(resource_key) else ""


def _mounted_titles():
    cloud = Path.home() / "Library" / "CloudStorage"
    titles = {}
    examined = 0
    deadline = monotonic() + MOUNT_SCAN_SECONDS
    for mount in cloud.glob("GoogleDrive-*"):
        if " (" in mount.name:
            continue
        for root in (mount / "My Drive", mount / "Shared drives"):
            for folder, dirs, files in os.walk(root):
                if monotonic() > deadline:
                    return titles
                dirs[:] = [name for name in dirs if not name.startswith(".")]
                for name in files:
                    examined += 1
                    if examined > 30_000 or len(titles) >= 4_000 or monotonic() > deadline:
                        return titles
                    pointer = Path(folder) / name
                    if pointer.suffix.lower() not in {".gdoc", ".gsheet", ".gslides"} or pointer.is_symlink():
                        continue
                    try:
                        with pointer.open("rb") as handle:
                            file_id = json.loads(handle.read(4096)).get("doc_id")
                        if isinstance(file_id, str) and FILE_ID.fullmatch(file_id):
                            titles.setdefault(file_id, pointer.stem[:300])
                    except (OSError, ValueError, AttributeError):
                        continue
    return titles


class DriveLinkedDocuments:
    """Bounded, asynchronous lookups and an in-memory cache for linked documents.

    Optional private Docs access uses question-bank-drive-oauth.json in data_dir.
    Supply a dedicated desktop OAuth client_id, client_secret, refresh_token, and
    scopes containing only DRIVE_SCOPE. Obtain consent using a loopback redirect
    and offline access. No Google desktop credentials are accessed.
    """

    def __init__(self, data_dir: Path):
        self._credentials = data_dir / "question-bank-drive-oauth.json"
        self._lock = Lock()
        self._oauth_lock = Lock()
        self._cache = OrderedDict()
        self._pending = set()
        self._jobs = deque()
        self._workers = 0
        self._titles = {}
        self._titles_expire = 0
        self._mount_scan_deadline = 0
        self._mount_refreshing = False
        self._token = ""
        self._token_expire = 0
        self._oauth_version = None

    def lookup(self, file_id: str, url: str) -> tuple[str, str]:
        key = _link_key(file_id, url)
        if key is None:
            return MISSING
        with self._lock:
            now = monotonic()
            if not self._mount_refreshing and now >= self._titles_expire:
                self._mount_refreshing = True
                self._mount_scan_deadline = now + MOUNT_SCAN_SECONDS
                Thread(target=self._refresh_titles, name="question-bank-drive-mount", daemon=True).start()
            mounted = self._titles.get(file_id, ""), ""
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                self._cache.move_to_end(key)
                title, text = cached[1]
                return title or mounted[0], text
            if key in self._pending or len(self._pending) >= 128:
                return mounted
            self._pending.add(key)
            self._jobs.append(key)
            if self._workers < min(2, len(self._pending)):
                self._workers += 1
                Thread(target=self._work, name="question-bank-drive", daemon=True).start()
            # Mounted titles are published as a complete dictionary by the worker.
            return mounted

    def pending(self) -> bool:
        with self._lock:
            return bool(self._pending) or (self._mount_refreshing and monotonic() < self._mount_scan_deadline)

    def _work(self):
        while True:
            with self._lock:
                if not self._jobs:
                    self._workers -= 1
                    return
                key = self._jobs.popleft()
            result = MISSING
            try:
                result = self._resolve(*key)
            except (OSError, HTTPException, ValueError):
                # A mount may disconnect and a shared link can become inaccessible.
                pass
            finally:
                with self._lock:
                    lifetime = CONTENT_CACHE_SECONDS if result[1] else MISS_CACHE_SECONDS
                    self._cache[key] = (monotonic() + lifetime, result)
                    self._cache.move_to_end(key)
                    while len(self._cache) > 256:
                        self._cache.popitem(last=False)
                    self._pending.discard(key)

    def _refresh_titles(self):
        titles = {}
        try:
            titles = _mounted_titles()
        except OSError:
            pass
        finally:
            with self._lock:
                self._titles = titles
                self._titles_expire = monotonic() + TITLE_CACHE_SECONDS
                self._mount_refreshing = False

    def _access_token(self):
        with self._oauth_lock:
            try:
                version = self._credentials.stat().st_mtime_ns
            except OSError:
                self._token = ""
                self._oauth_version = None
                return ""
            if version == self._oauth_version and monotonic() < self._token_expire:
                return self._token
            self._oauth_version = version
            self._token = ""
            self._token_expire = monotonic() + MISS_CACHE_SECONDS
            try:
                with self._credentials.open("rb") as handle:
                    credentials = json.loads(handle.read(16 * 1024))
                scopes = credentials.get("scopes", [])
                if scopes != [DRIVE_SCOPE] or credentials.get("type", "authorized_user") != "authorized_user":
                    return ""
                params = {field: credentials[field] for field in ("client_id", "client_secret", "refresh_token")}
                params.update(grant_type="refresh_token", scope=DRIVE_SCOPE)
                payload = _json_request(GOOGLE_API, "https://oauth2.googleapis.com/token",
                                        data=urlencode(params).encode("ascii"))
                received_scopes = payload.get("scope", DRIVE_SCOPE).split()
                token = payload.get("access_token")
                if not isinstance(token, str) or not token or set(received_scopes) != {DRIVE_SCOPE}:
                    return ""
                lifetime = min(3600, int(payload.get("expires_in", 3600)))
                self._token_expire = monotonic() + max(1, lifetime - 30)
                self._token = token
            except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
                pass
            return self._token

    def _resolve(self, file_id, resource_key):
        token = self._access_token()
        if token:
            try:
                return self._private_doc(file_id, resource_key, token)
            except (OSError, HTTPException, ValueError):
                pass
        params = {"format": "txt"}
        if resource_key:
            params["resourcekey"] = resource_key
        export = f"https://docs.google.com/document/d/{file_id}/export?{urlencode(params)}"
        try:
            headers, body = _request(PUBLIC_EXPORT, export)
        except (OSError, HTTPException, ValueError):
            return MISSING
        if headers.get_content_type() != "text/plain":
            return MISSING
        return _title_from_export(headers), body.decode("utf-8", "replace")

    def _private_doc(self, file_id, resource_key, token):
        url = f"https://www.googleapis.com/drive/v3/files/{file_id}"
        headers = {"Authorization": f"Bearer {token}"}
        if resource_key:
            headers["X-Goog-Drive-Resource-Keys"] = f"{file_id}/{resource_key}"
        query = urlencode({"fields": "name,mimeType,trashed,capabilities(canDownload)", "supportsAllDrives": "true"})
        metadata = _json_request(GOOGLE_API, f"{url}?{query}", headers=headers)
        if metadata.get("trashed"):
            return MISSING
        title = str(metadata.get("name", "")).strip()[:300]
        capabilities = metadata.get("capabilities")
        if not isinstance(capabilities, dict) or not capabilities.get("canDownload"):
            return title, ""
        mime = str(metadata.get("mimeType", ""))
        if mime == NATIVE_DOCUMENT:
            download = f"{url}/export?mimeType=text%2Fplain"
        elif _is_text_mime(mime):
            download = f"{url}?alt=media&supportsAllDrives=true"
        else:
            return title, ""
        try:
            response, body = _request(GOOGLE_API, download, headers=headers)
        except (OSError, HTTPException):
            return title, ""
        response_mime = response.get_content_type()
        readable = response_mime == "text/plain" if mime == NATIVE_DOCUMENT else _is_text_mime(response_mime)
        text = body.decode("utf-8", "replace") if readable else ""
        return title, text


def _is_text_mime(mime):
    return mime.startswith("text/") or mime == "application/json" or mime.endswith("+json")
