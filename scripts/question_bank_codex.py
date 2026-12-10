"""Find explicit drawing references in saved user-facing Codex messages."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from functools import lru_cache
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from .codex_handoff import THREAD_ID
except ImportError:
    from codex_handoff import THREAD_ID


_DRAWING_ID = r"[A-Za-z0-9_-]{1,100}"
_ROLLOUT = re.compile(rf"rollout-.+-({THREAD_ID})(?:_{THREAD_ID})?\.jsonl(?:\.zst)?", re.IGNORECASE)
_FIELD = re.compile(
    rf"""(?<![?&/])\b(?:drawingId|drawing_id|drawing[ \t]+id)\b[\"'`]?(?:\s*[:=]\s*|[ \t]+(?:is[ \t]+)?)[\"'`]?({_DRAWING_ID})(?![\w-]|\.[A-Za-z0-9_-])""",
    re.IGNORECASE,
)
_URL = re.compile(
    r"""https?://[^\s<>\"'`]+|(?<![\w:/])/[^\s<>\"'`?]*\?[^\s<>\"'`]+""",
    re.IGNORECASE,
)
_DESIGN_ROUTES = {
    '/system-design', '/system-design/', '/system-design/index.html', '/system-design/drawing',
    '/static/practice/', '/static/practice/index.html', '/static/practice/drawing',
}
_LOCAL_HOSTS = frozenset({'localhost', '127.0.0.1', '::1'})


def _object(line: bytes) -> dict:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _message_text(record: dict) -> Iterable[str]:
    body = record.get('payload')
    if not isinstance(body, dict):
        return
    if record.get('type') == 'event_msg' and body.get('type') in ('user_message', 'agent_message'):
        message = body.get('message')
        if isinstance(message, str):
            yield message
    elif (record.get('type') == 'response_item' and body.get('type') == 'message'
          and body.get('role') in ('user', 'assistant')):
        content = body.get('content')
        if isinstance(content, str):
            yield content
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get('type') in ('text', 'input_text', 'output_text'):
                    text = part.get('text')
                    if isinstance(text, str):
                        yield text


def _url_drawing(url: str, hosts: frozenset[str]) -> str | None:
    try:
        parts = urlsplit(unescape(url.rstrip('.,;!?)]}')))
        query = parse_qs(parts.query, keep_blank_values=True)
        if parts.netloc and (parts.hostname not in hosts or parts.username is not None or parts.password is not None):
            return None
        if parts.path not in _DESIGN_ROUTES and not (
            parts.path in ('', '/', '/index.html') and query.get('mode', ['']) in ([''], ['system-design'], ['review'])
        ):
            return None
        ids = query.get('drawingId', [])
        return ids[0] if len(ids) == 1 and re.fullmatch(_DRAWING_ID, ids[0]) else None
    except ValueError:
        return None


def _drawing_refs(text: str, hosts: frozenset[str], paths: tuple[tuple[str, str], ...]) -> set[str]:
    refs = set()

    def take_url(match: re.Match[str]) -> str:
        ident = _url_drawing(match[0], hosts)
        if ident is not None:
            refs.add(ident)
        return ' '

    # Strip URLs before considering field names, so an unrelated URL query cannot match as a field.
    plain = _URL.sub(take_url, text)
    refs.update(_FIELD.findall(plain))
    if paths:
        plain = unquote(plain).replace('file://', '')
        for path, ident in paths:
            if re.search(rf"(?<![\w./%-]){re.escape(path)}(?![\w./%-])", plain):
                refs.add(ident)
    return refs


@contextmanager
def _rollout_stream(path: Path, zstd: str | None):
    if path.suffix != '.zst':
        with path.open('rb') as stream:
            yield stream
        return
    if not zstd:
        raise FileNotFoundError('zstd is required to read this compressed Codex session')
    with subprocess.Popen([zstd, '-qdc', '--', str(path)], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        with process.stdout as stream:
            yield stream


@lru_cache(maxsize=1024)
def _read_rollout(path: Path, ident: str, fingerprint: tuple[int, ...], hosts: frozenset[str],
                  paths: tuple[tuple[str, str], ...], zstd: str | None) -> frozenset[str]:
    # The fingerprint invalidates the cache when a rollout changes. Only identifiers are retained.
    refs: set[str] = set()
    export_paths = bool(paths) and all(name.lower().endswith('.excalidraw') for name, _ in paths)
    with _rollout_stream(path, zstd) as stream:
        first = _object(stream.readline())
        meta = first.get('payload')
        if first.get('type') != 'session_meta' or not isinstance(meta, dict) or str(meta.get('id')).lower() != ident:
            return frozenset()
        source = meta.get('source')
        if meta.get('thread_source') == 'subagent' or (isinstance(source, dict) and 'subagent' in source):
            return frozenset()
        for line in stream:
            if b'"message"' not in line:
                continue
            # Normal drawing IDs and export names keep these ASCII words when JSON or URLs encode them.
            if not paths or export_paths:
                folded = line.lower()
                if b'drawing' not in folded and (not export_paths or b'excalidraw' not in folded):
                    continue
            for text in _message_text(_object(line)):
                refs.update(_drawing_refs(text, hosts, paths))
    return frozenset(refs)


def _session_titles(codex_home: Path, ids: set[str]) -> dict[str, str]:
    titles: dict[str, str] = {}
    index = codex_home / 'session_index.jsonl'
    try:
        if index.is_symlink():
            return titles
        with index.open('rb') as stream:
            for line in stream:
                entry = _object(line)
                ident, title = entry.get('id'), entry.get('thread_name')
                if isinstance(ident, str) and ident.lower() in ids and isinstance(title, str):
                    label = ''.join(char for char in ' '.join(title.split()) if char.isprintable())[:160]
                    if label:
                        titles[ident.lower()] = label
    except OSError:
        pass
    return titles


def codex_backlinks(drawings: list[dict], codex_home: Path, *, origins: Iterable[str] = (),
                    drawing_paths: Mapping[str, str] | None = None) -> dict[str, list[dict[str, str]]]:
    """Return local Codex chat links keyed by drawing ID.

    Optional file references map an absolute path to a known drawing ID.
    """
    ids = {entry['drawingId'] for entry in drawings
           if isinstance(entry, dict) and isinstance(entry.get('drawingId'), str)}
    if not ids:
        return {}
    hosts = _LOCAL_HOSTS.union(host for origin in origins if (host := urlsplit(origin).hostname))
    paths = tuple(sorted((path, ident) for path, ident in (drawing_paths or {}).items()
                         if ident in ids and Path(path).is_absolute()))
    # macOS LaunchAgents may have a minimal PATH that omits Homebrew.
    zstd = shutil.which('zstd') or shutil.which('zstd', path='/opt/homebrew/bin:/usr/local/bin')
    matches: dict[str, set[str]] = {}
    recency: dict[str, int] = {}
    for folder in ('sessions', 'archived_sessions'):
        directory = codex_home / folder
        if directory.is_symlink():
            continue
        for path in directory.rglob('rollout-*.jsonl*'):
            match = _ROLLOUT.fullmatch(path.name)
            if not match or path.is_symlink():
                continue
            ident = match[1].lower()
            try:
                info = path.stat()
                fingerprint = (info.st_ino, info.st_mtime_ns, info.st_size)
                refs = _read_rollout(path, ident, fingerprint, hosts, paths, zstd) & ids
            except OSError:
                continue
            if refs:
                matches.setdefault(ident, set()).update(refs)
                recency[ident] = max(recency.get(ident, 0), info.st_mtime_ns)
    if not matches:
        return {}
    titles = _session_titles(codex_home, set(matches))
    result: dict[str, list[dict[str, str]]] = {}
    for ident in sorted(matches, key=lambda key: (-recency[key], key)):
        label = titles.get(ident, f'Codex session {ident}')
        source = {'kind': 'codex', 'label': label, 'url': f'codex://threads/{ident}',
                  'text': f'{label} {ident}' if ident not in label.lower() else label}
        for drawing in matches[ident]:
            result.setdefault(drawing, []).append(source.copy())
    return result
