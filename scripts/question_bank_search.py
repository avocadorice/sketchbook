"""Search links from the saved Excalidraw library and its local Codex history."""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

if __package__:
    from .question_bank_codex import codex_backlinks
    from .question_bank_drive import DriveLinkedDocuments
else:
    from question_bank_codex import codex_backlinks
    from question_bank_drive import DriveLinkedDocuments

URL = re.compile(r"""(?:https?://|codex://)[^\s<>"'`]+""", re.IGNORECASE)
THREAD = re.compile(r"codex://threads/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/?", re.IGNORECASE)
DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{10,160}")
DOC_PATH = re.compile(r"/(?:document|spreadsheets|presentation|drawings|forms)/(?:u/\d+/)?d/([^/]+)")
DRIVE_PATH = re.compile(r"/(?:file/d|drive/(?:u/\d+/)?folders)/([^/]+)")


@dataclass(frozen=True)
class Reference:
    kind: str
    label: str
    url: str
    file_id: str = ""


def source_fields(entry: dict, problem: dict) -> Iterator[tuple[str, str]]:
    for key in ("source", "description", "intuition"):
        yield "", problem.get(key) or ""
    for draft in (entry.get("draft") or {}, *(entry.get("drafts") or {}).values()):
        yield "", draft.get("notes") or ""
        yield from element_fields((draft.get("scene") or {}).get("elements") or [])
    for chapter in (entry.get("attempt") or {}).get("chapters") or []:
        yield "", chapter.get("notes") or ""
        delta = chapter.get("delta") or {}
        yield from element_fields(delta.get("added") or [])
        yield from element_fields(change.get("set") or {} for change in delta.get("changed") or [])


def element_fields(elements) -> Iterator[tuple[str, str]]:
    for element in elements:
        if element.get("isDeleted"):
            continue
        label = str(element.get("originalText") or element.get("text") or "").strip()
        if URL.search(label):
            label = ""
        yield label[:120], element.get("link") or ""
        yield "", element.get("text") or ""
        yield "", element.get("originalText") or ""


def trim_url(raw: str) -> str:
    raw = raw.rstrip(".,;!?")
    for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
        while raw.endswith(closing) and raw.count(closing) > raw.count(opening):
            raw = raw[:-1]
    return raw


def reference(raw: str, label: str) -> Reference | None:
    if len(raw) > 4096:
        return None
    link = trim_url(raw)
    thread = THREAD.fullmatch(link)
    if thread:
        ident = thread[1].lower()
        return Reference("codex", label or ident, f"codex://threads/{ident}")
    try:
        parsed = urlsplit(link)
        host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not host or parsed.username is not None:
        return None
    if host in ("docs.google.com", "drive.google.com"):
        match = (DOC_PATH if host == "docs.google.com" else DRIVE_PATH).match(parsed.path)
        ident = match[1] if match else ""
        if host == "drive.google.com" and parsed.path in ("/open", "/uc"):
            ident = parse_qs(parsed.query).get("id", [""])[0]
        if DRIVE_ID.fullmatch(ident):
            return Reference("drive", label or f"Document {ident[:12]}", link, ident)
    return Reference("link", label or host, link)


def drawing_references(entries: list[dict], problems: list[dict]) -> dict[str, list[Reference]]:
    by_problem = {problem.get("id"): problem for problem in problems}
    result = {}
    for entry in entries:
        ident = entry.get("drawingId")
        if not isinstance(ident, str) or not ident:
            continue
        refs: dict[str, Reference] = {}
        for label, content in source_fields(entry, by_problem.get(entry.get("problemId"), {})):
            if not isinstance(content, str):
                continue
            for candidate in URL.findall(content):
                link = reference(candidate, label)
                if link:
                    refs.setdefault(link.url, link)
        if refs:
            result[ident] = list(refs.values())
    return result


def normalized(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value).casefold() if not unicodedata.combining(char))


class DrawingSearch:
    def __init__(
        self,
        load_project: Callable[[], dict | None],
        data: Path,
        codex_home: Path,
        public_origins: tuple[str, ...] = (),
    ):
        self.load_project = load_project
        self.codex_home = codex_home
        self.public_origins = public_origins
        self.export_paths = data / "question-bank-codex-drawing-paths.json"
        self.drive = DriveLinkedDocuments(data)
        self.lock = threading.Lock()
        self.revision = None
        self.references: dict[str, list[Reference]] = {}
        self.backlink_ids = frozenset()
        self.backlinks: dict[str, list[dict[str, str]]] = {}
        self.backlink_refresh = 0.0

    def mapped_export_paths(self) -> dict[str, str]:
        try:
            with self.export_paths.open("rb") as handle:
                aliases = json.loads(handle.read(1024 * 1024))
        except (OSError, ValueError):
            return {}
        if not isinstance(aliases, dict):
            return {}
        return {path: ident for path, ident in aliases.items() if isinstance(ident, str)}

    def search(self, query: str) -> dict:
        terms = normalized(query).split()
        if not terms:
            return {"matches": {}}
        with self.lock:
            saved = self.load_project()
            if not saved:
                return {"matches": {}}
            project = saved["project"]
            entries = [project, *(project.get("past") or [])]
            ids = frozenset(entry.get("drawingId") for entry in entries)
            if self.revision != saved["revision"]:
                self.references = drawing_references(entries, project.get("problems") or [])
                self.revision = saved["revision"]
            if ids != self.backlink_ids or self.backlink_refresh <= time.monotonic():
                self.backlinks = codex_backlinks(
                    entries, self.codex_home, origins=self.public_origins, drawing_paths=self.mapped_export_paths(),
                )
                self.backlink_ids = ids
                self.backlink_refresh = time.monotonic() + 15
            references, backlinks = self.references, self.backlinks

        matches = {}
        for ident in references.keys() | backlinks.keys():
            sources = {}
            for link in references.get(ident, []):
                google_title, google_text = self.drive.lookup(link.file_id, link.url) if link.file_id else ("", "")
                source = {"kind": link.kind, "label": google_title or link.label, "url": link.url}
                text = normalized(f"{link.label} {google_title} {link.url} {unquote(link.url)} {google_text}")
                if all(term in text for term in terms):
                    sources[link.url] = source
            for source in backlinks.get(ident, []):
                text = normalized(f'{source["text"]} {source["url"]}')
                if all(term in text for term in terms):
                    sources[source["url"]] = {key: source[key] for key in ("kind", "label", "url")}
            if sources:
                matches[ident] = {"sources": list(sources.values())[:8]}
        result = {"matches": matches}
        if self.drive.pending():
            result["pending"] = True
        return result
