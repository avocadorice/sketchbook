from email.message import Message
import json
from pathlib import Path
import stat
import sys
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import connect_question_bank_drive as connect
import question_bank_drive as drive


FILE_ID = "example-document-A1"
LINK = f"https://docs.google.com/document/d/{FILE_ID}/edit"


def headers(mime_type, filename=None):
    result = Message()
    result["Content-Type"] = mime_type
    if filename:
        result["Content-Disposition"] = f'attachment; filename="{filename}"'
    return result


def wait_for_lookup(provider):
    deadline = monotonic() + 3
    while provider.pending() and monotonic() < deadline:
        sleep(0.01)
    assert not provider.pending()


def test_workers_deduplicate_use_canonical_exports_and_cache_text(tmp_path, monkeypatch):
    monkeypatch.setattr(drive, "_mounted_titles", lambda: {})
    requested = Event()
    release = Event()
    requests = []

    def request(opener, url):
        requests.append((opener, url))
        assert opener is drive.PUBLIC_EXPORT
        assert url == f"https://docs.google.com/document/d/{FILE_ID}/export?format=txt&resourcekey=some-key"
        requested.set()
        if not release.wait(timeout=2):
            raise TimeoutError()
        return headers("text/plain; charset=utf-8", "Use Case.txt"), b"Concurrent writes need a unique key."

    monkeypatch.setattr(drive, "_request", request)
    provider = drive.DriveLinkedDocuments(tmp_path)
    link = LINK + "?resourcekey=some-key&export=ignored"
    assert provider.lookup(FILE_ID, link) == ("", "")
    assert requested.wait(timeout=2)
    assert provider.pending()
    assert provider.lookup(FILE_ID, link) == ("", "")
    assert provider.lookup(FILE_ID, "https://outside.example/document") == ("", "")
    assert len(requests) == 1
    release.set()
    wait_for_lookup(provider)
    assert provider.lookup(FILE_ID, link) == ("Use Case", "Concurrent writes need a unique key.")
    assert len(requests) == 1


def test_mounted_title_and_negative_result_when_export_is_not_text(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    mount = tmp_path / "Library" / "CloudStorage" / "GoogleDrive-person" / "My Drive"
    mount.mkdir(parents=True)
    (mount / "Name on Drive.gdoc").write_text(json.dumps({"doc_id": FILE_ID}))
    calls = []

    def request(*args):
        calls.append(args)
        return headers("text/html"), b"<html>Sign in</html>"

    monkeypatch.setattr(drive, "_request", request)
    provider = drive.DriveLinkedDocuments(tmp_path)
    provider.lookup(FILE_ID, LINK)
    wait_for_lookup(provider)
    assert provider.lookup(FILE_ID, LINK) == ("Name on Drive", "")
    assert len(calls) == 1


@pytest.mark.parametrize(("mime", "download", "response_mime"), [
    (drive.NATIVE_DOCUMENT, "/export?mimeType=text%2Fplain", "text/plain"),
    ("application/json", "?alt=media&supportsAllDrives=true", "application/json"),
    ("text/markdown", "?alt=media&supportsAllDrives=true", "text/markdown"),
])
def test_private_doc_uses_read_only_oauth_and_bounded_download(tmp_path, monkeypatch, mime, download, response_mime):
    credentials = {
        "client_id": "test-client", "client_secret": "test-secret", "refresh_token": "test-refresh",
        "scopes": [drive.DRIVE_SCOPE],
    }
    (tmp_path / "question-bank-drive-oauth.json").write_text(json.dumps(credentials))
    monkeypatch.setattr(drive, "_mounted_titles", lambda: {})
    calls = []

    def request(opener, url, *, headers=None, data=None, limit=None):
        calls.append(url)
        assert opener is drive.GOOGLE_API
        if url == "https://oauth2.googleapis.com/token":
            assert parse_qs(data.decode())["scope"] == [drive.DRIVE_SCOPE]
            assert not headers
            return response_headers("application/json"), b'{"access_token":"test-access","expires_in":3600}'
        assert urlsplit(url).hostname == "www.googleapis.com"
        assert headers == {"Authorization": "Bearer test-access",
                           "X-Goog-Drive-Resource-Keys": f"{FILE_ID}/some-key"}
        if url.endswith(download):
            return response_headers(response_mime), b"Private linked text."
        assert f"/drive/v3/files/{FILE_ID}?" in url
        metadata = {"name": "Private Doc", "mimeType": mime,
                    "capabilities": {"canDownload": True}}
        return response_headers("application/json"), json.dumps(metadata).encode()

    response_headers = headers
    monkeypatch.setattr(drive, "_request", request)
    provider = drive.DriveLinkedDocuments(tmp_path)
    link = LINK + "?resourcekey=some-key"
    provider.lookup(FILE_ID, link)
    wait_for_lookup(provider)
    assert provider.lookup(FILE_ID, link) == ("Private Doc", "Private linked text.")
    assert len(calls) == 3


def test_redirects_keep_authenticated_requests_at_the_original_endpoint():
    origin = Request("https://docs.google.com/document/d/id/export?format=txt")
    target = "https://doc-example.googleusercontent.com/document"
    redirect = drive._ExportRedirect().redirect_request
    assert redirect(origin, None, 302, "", {}, target).full_url == target
    for outside in ("http://docs.google.com", "https://outside.example", "https://docs.google.com.outside.example"):
        assert redirect(origin, None, 302, "", {}, outside) is None
    assert drive._NoRedirect().redirect_request(origin, None, 302, "", {}, target) is None


def test_connect_uses_loopback_pkce_and_stores_only_a_separate_private_refresh_token(tmp_path, monkeypatch):
    client = tmp_path / "desktop-client.json"
    client.write_text(json.dumps({"installed": {
        "client_id": "test-client", "client_secret": "test-secret",
        "token_uri": "https://outside.example/token",
    }}))

    def local_server(**options):
        assert options["host"] == "127.0.0.1"
        assert options["port"] == 0
        assert options["prompt"] == "consent"
        return SimpleNamespace(refresh_token="test-refresh", scopes=[drive.DRIVE_SCOPE], granted_scopes=None,
                               client_id="test-client", client_secret="test-secret", token="do-not-store")

    def client_flow(config, scopes, autogenerate_code_verifier):
        assert config["installed"]["token_uri"] == "https://oauth2.googleapis.com/token"
        assert scopes == [drive.DRIVE_SCOPE]
        assert autogenerate_code_verifier is True
        return SimpleNamespace(run_local_server=local_server)

    monkeypatch.setitem(sys.modules, "google_auth_oauthlib.flow",
                        SimpleNamespace(InstalledAppFlow=SimpleNamespace(from_client_config=client_flow)))
    data = tmp_path / "data"
    assert connect.main([str(client), "--data-dir", str(data)]) == 0
    credential_path = data / "question-bank-drive-oauth.json"
    assert stat.S_IMODE(credential_path.stat().st_mode) == 0o600
    assert json.loads(credential_path.read_text()) == {
        "type": "authorized_user", "client_id": "test-client", "client_secret": "test-secret",
        "refresh_token": "test-refresh", "scopes": [drive.DRIVE_SCOPE],
    }
    assert list(data.iterdir()) == [credential_path]
