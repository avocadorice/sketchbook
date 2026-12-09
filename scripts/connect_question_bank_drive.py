"""Authorize the Question Bank host to read the Google Drive files linked in sketches."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from question_bank_drive import DRIVE_SCOPE


def desktop_client(path):
    with path.open("rb") as source:
        config = json.loads(source.read(16 * 1024))
    installed = config.get("installed") if isinstance(config, dict) else None
    if not isinstance(installed, dict):
        raise ValueError("The Google OAuth client must be of type Desktop app.")
    if not all(isinstance(installed.get(key), str) and installed[key] for key in ("client_id", "client_secret")):
        raise ValueError("The Google OAuth client JSON is missing its client ID or secret.")
    return {
        "installed": {
            "client_id": installed["client_id"],
            "client_secret": installed["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


def save_credentials(destination, credentials):
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix=".drive-credentials-", dir=destination.parent, delete=False,
    ) as temporary:
        path = Path(temporary.name)
        try:
            temporary.write(json.dumps(credentials) + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client_json", type=Path, help="Downloaded Google Desktop OAuth client JSON")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / ".local",
                        help="System Design server data directory (default: this project's .local)")
    args = parser.parse_args(argv)
    try:
        config = desktop_client(args.client_json)
    except (OSError, ValueError):
        parser.exit(1, "Could not read a Google Desktop OAuth client JSON. Check the file and its app type.\n")

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        parser.exit(1, "Run this command with: uv run --with google-auth-oauthlib ...\n")

    flow = InstalledAppFlow.from_client_config(config, [DRIVE_SCOPE], autogenerate_code_verifier=True)
    print("Complete the Google Drive read-only consent in your browser.", flush=True)
    try:
        credentials = flow.run_local_server(
            host="127.0.0.1", port=0, timeout_seconds=300, prompt="consent",
            authorization_prompt_message=None,
            success_message="Drive consent received. You can return to Terminal.",
        )
    except KeyboardInterrupt:
        parser.exit(1, "Google Drive authorization canceled.\n")
    except Exception:
        parser.exit(1, "Google Drive authorization did not complete. Check the OAuth client and try again.\n")

    if not credentials.refresh_token or set(credentials.granted_scopes or credentials.scopes or ()) != {DRIVE_SCOPE}:
        parser.exit(1, "Google did not grant ongoing read-only Drive access. Try again.\n")
    try:
        destination = args.data_dir / "question-bank-drive-oauth.json"
        save_credentials(destination, {
            "type": "authorized_user",
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "refresh_token": credentials.refresh_token,
            "scopes": [DRIVE_SCOPE],
        })
    except OSError:
        parser.exit(1, "Could not securely save the Drive connection in the server data directory.\n")
    print("Google Drive connected for Question Bank. New searches will use it automatically.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
