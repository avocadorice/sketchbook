"""The practice server shares one attempt across devices without silent overwrites or file leaks."""

import importlib.util
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location(
    "practice_server", ROOT / "scripts/practice_server.py"
)
practice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(practice)

PROJECT = {"attempt": {"chapters": []}, "draft": {"index": None}, "files": {}}
HEADERS = {"Content-Type": "application/json", "X-Nexo-Practice": "1"}


@pytest.fixture
def running(tmp_path):
    (tmp_path / "dist/practice").mkdir(parents=True)
    (tmp_path / "dist/practice/index.html").write_text("<h1>practice</h1>")
    (tmp_path / "__init__.py").write_text("SECRET = 1\n")
    httpd = practice.server(tmp_path, "127.0.0.1", 0, codex_home=tmp_path / "codex")
    Thread(target=httpd.serve_forever, daemon=True).start()
    yield tmp_path, httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    data = json.dumps(body) if body is not None else None
    connection.request(method, path, data, headers or {})
    response = connection.getresponse()
    payload = response.read()
    connection.close()
    return response, json.loads(payload) if payload.startswith(b"{") else payload


def save(port, expected, project=PROJECT, headers=HEADERS):
    body = {"expected_revision": expected, "project": project}
    return call(port, "PUT", practice.API, body, headers)


def test_drawing_search_combines_codex_history_and_links_from_saved_scenes(running):
    from test_codex_handoff import LINK, item, rollout

    root, port = running
    export = root / "Circuit sketch.excalidraw"
    (root / ".local/question-bank-codex-drawing-paths.json").write_text(json.dumps({str(export): "drawing-two"}))
    rollout(root / "codex", [item("message", role="user", content=f"Open [this sketch](<{export}>)")])
    linked_session = "d4e1f747-247d-47f2-a35f-3cda9330b047"
    drive_id = "drive-fixture-file-123"
    drive_url = f"https://docs.google.com/document/d/{drive_id}/edit"
    archived_url = "https://example.org/published/previous-checkpoint"
    project = {
        **PROJECT, "drawingId": "drawing-one",
        "draft": {"index": None, "scene": {"elements": [
            {"id": "codex", "link": f"codex://threads/{linked_session}", "text": "Planning session"},
            {"id": "drive", "text": f"Read the notes ({drive_url})."},
        ]}},
        "past": [{
            **PROJECT, "drawingId": "drawing-two",
            "attempt": {"chapters": [{"delta": {"changed": [{"id": "link", "set": {"link": archived_url}}]}}]},
        }],
    }
    assert save(port, None, project)[0].status == 200

    def lookup(ident, url):
        assert ident == drive_id and url == drive_url
        return "Design notes", "Secondary reference mentions café synchronization."

    practice.PracticeHandler.drawing_search.drive = SimpleNamespace(lookup=lookup, pending=lambda: False)

    def search(term):
        response, result = call(port, "GET", f"{practice.DRAWING_SEARCH_API}?{urlencode({'q': term})}")
        assert response.status == 200
        return result["matches"]

    assert search(linked_session) == {
        "drawing-one": {"sources": [{"kind": "codex", "label": "Planning session", "url": f"codex://threads/{linked_session}"}]},
    }
    assert list(search(LINK.rsplit("/", 1)[-1])) == ["drawing-two"]
    assert search("CAFE synchronization") == {
        "drawing-one": {"sources": [{"kind": "drive", "label": "Design notes", "url": drive_url}]},
    }
    assert list(search(drive_id)) == ["drawing-one"]
    assert list(search(archived_url)) == ["drawing-two"]
    assert search("missing reference") == {}


def test_empty_then_saved_attempt_is_shared_and_marked_as_host_storage(running):
    root, port = running
    response, _ = call(port, "GET", practice.API)
    assert response.status == 204 and response.getheader("X-Nexo-Practice-Store") == "host"
    response, result = save(port, None)
    assert response.status == 200
    response, saved = call(port, "GET", practice.API)
    assert saved == {"revision": result["revision"], "project": PROJECT}
    assert json.loads((root / ".local/practice/project.json").read_text()) == saved


def test_desktop_link_uses_existing_tutor_route_and_returns_attachment_receipt(running):
    from test_codex_handoff import LINK, item, load_session, rollout, wait
    root, port = running
    home = root / 'synthetic-codex'
    rollout(home, [item('message', role='user', content='Desktop context')])
    tutor = practice.PracticeHandler.tutor
    tutor.session_loader = lambda link: load_session(link, home)
    prompts = []
    def runner(provider, effort, prompt, *args):
        prompts.append(prompt)
        return 'Continue here.'
    tutor.runner = runner
    response, result = call(port, 'POST', '/static/practice/api/tutor/ask', {
        'id': 'handoff-drawing', 'revision': 0, 'question': LINK, 'context': {'checkpointId': 'only'}
    }, HEADERS)
    assert response.status == 200
    assert result['turns'][0]['handoff']['link'] == LINK
    wait(tutor, 'handoff-drawing')
    assert 'Desktop context' in prompts[-1]
    assert 'context' not in tutor.public('handoff-drawing')['turns'][0]


def test_stale_revision_is_rejected_and_keeps_the_winner(running):
    _, port = running
    _, first = save(port, None)
    with ThreadPoolExecutor(4) as pool:
        statuses = sorted(
            response.status
            for response, _ in pool.map(lambda _: save(port, first["revision"]), range(4))
        )
    assert statuses == [200, 409, 409, 409]
    response, _ = save(port, first["revision"])
    assert response.status == 409


def test_daily_backup_keeps_the_first_saved_version(running):
    root, port = running
    _, first = save(port, None)
    _, second = save(port, first["revision"], {**PROJECT, "note": "second"})
    save(port, second["revision"], {**PROJECT, "note": "third"})
    backups = list((root / ".local/practice/backups").glob("*.json"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text()) == {"revision": first["revision"], "project": PROJECT}


def test_drawing_archive_persists_independently_of_project_saves(running):
    root, port = running
    project = {
        **PROJECT,
        "problemId": "shared-problem",
        "drawingId": "drawing-one",
        "past": [{"problemId": "shared-problem", "drawingId": "drawing-two"}],
    }
    _, first = save(port, None, project)
    _, empty = call(port, "GET", practice.DRAWING_ARCHIVE_API)
    assert empty == {"archivedDrawingIds": []}

    url = practice.DRAWING_ARCHIVE_API + "/drawing-two"
    response, archived = call(port, "PUT", url, {"archived": True}, HEADERS)
    assert response.status == 200
    assert archived == {"archivedDrawingIds": ["drawing-two"]}
    assert call(port, "GET", practice.API)[1] == {"revision": first["revision"], "project": project}

    # A window editing from before the archive can still save at its original revision.
    updated = {**project, "draft": {"index": None, "notes": "Later edits"}}
    response, second = save(port, first["revision"], updated)
    assert response.status == 200
    assert call(port, "GET", practice.DRAWING_ARCHIVE_API)[1] == archived
    archive = practice.DrawingArchive(root / ".local/practice/drawing-archive.json")
    assert archive.list_ids() == ["drawing-two"]

    response, restored = call(port, "PUT", url, {"archived": False}, HEADERS)
    assert response.status == 200
    assert restored == {"archivedDrawingIds": []}
    assert archive.list_ids() == []
    assert call(port, "GET", practice.API)[1] == {"revision": second["revision"], "project": updated}


def test_drawing_archive_concurrent_updates_and_request_validation(running):
    _, port = running
    path = practice.DRAWING_ARCHIVE_API
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda ident: call(port, "PUT", path + "/" + ident, {"archived": True}, HEADERS), ["one", "two"]))
    assert all(response.status == 200 for response, _ in outcomes)
    assert call(port, "PUT", path + "/%2E%2E", {"archived": True}, HEADERS)[0].status == 400
    assert call(port, "PUT", path + "/three", {"archived": "false"}, HEADERS)[0].status == 400
    assert call(port, "PUT", path + "/three", {"archived": True}, {"Content-Type": "application/json"})[0].status == 403
    response, archive = call(port, "GET", path)
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    assert archive == {"archivedDrawingIds": ["one", "two"]}


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Type": "application/json"},
        {"Content-Type": "text/plain", "X-Nexo-Practice": "1"},
    ],
)
def test_cross_site_style_writes_are_refused(running, headers):
    _, port = running
    response, _ = save(port, None, headers=headers)
    assert response.status == 403
    assert call(port, "GET", practice.API)[0].status == 204


@pytest.mark.parametrize(
    "body",
    [
        {"project": PROJECT},
        {"expected_revision": "", "project": PROJECT},
        {"expected_revision": None, "project": {"draft": {}}},
    ],
)
def test_malformed_saves_are_refused(running, body):
    _, port = running
    assert call(port, "PUT", practice.API, body, HEADERS)[0].status == 400


def test_serves_only_static_pages(running):
    _, port = running
    response, body = call(port, "GET", "/static/practice/index.html")
    assert response.getheader("Cache-Control") == "no-cache"
    assert response.status == 200 and b"practice" in body
    for path in ["/static/../__init__.py", "/static/%2e%2e/__init__.py", "/__init__.py"]:
        response, body = call(port, "GET", path)
        assert b"SECRET" not in body
        assert response.status in {302, 404}
    assert call(port, "POST", practice.API, PROJECT, HEADERS)[0].status == 404


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ("127.0.0.1", True),
        ("192.168.1.20", True),
        ("10.0.0.5", True),
        ("::ffff:192.168.1.20", True),
        ("fe80::1", True),
        ("100.101.102.87", True),
        ("8.8.8.8", False),
        ("2001:4860:4860::8888", False),
    ],
)
def test_only_local_network_clients_are_answered(address, allowed):
    assert practice.private_client(address) is allowed


def test_old_editor_cannot_drop_problem_relationships(running):
    _, port = running
    _, first = save(port, None, {**PROJECT, "schemaVersion": 2, "problems": [{"id": "p", "title": "Example"}]})
    response, result = save(port, first["revision"])
    assert response.status == 400
    assert "Reload" in result["error"]


def test_tutor_image_endpoint_serves_only_png_ids(running):
    root, port = running
    ident = 'a' * 32
    raw = b'\x89PNG\r\n\x1a\nexample'
    (root / '.local/tutor' / (ident + '.png')).write_bytes(raw)
    response, result = call(port, 'GET', '/static/practice/api/tutor/image/' + ident)
    assert response.status == 200 and result == raw
    assert response.getheader('Content-Type') == 'image/png'
    response, _ = call(port, 'GET', '/static/practice/api/tutor/image/not-a-png')
    assert response.status == 400
