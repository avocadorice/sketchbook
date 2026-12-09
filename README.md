# Excalidraw

A standalone Excalidraw canvas with Tutor, served from `/system-design/index.html`. The directory and storage identifiers retain their historical names so existing drawings, images, checkpoints, drafts and tutor conversations stay compatible.

The app opens directly to the drawing. **Past Excalidraws** opens the separate **Question Bank**, where search covers titles, tags and text in saved sketches and checkpoints. There are no Problems/Current problem tabs, tag filters, Focus toggles or Review controls in the editor. Archived checkpoints remain available through **Sketch details**.

Question Bank can search Google Drive links pasted in drawings. Linked public Google Docs can contribute their text. For private Docs and text files, enable the Drive API in a Google Cloud project you own, create a **Desktop app** OAuth client, then run this once on the Mac hosting Excalidraw. Google offers a Personal mode for creator-only projects. [Google OAuth setup](https://support.google.com/cloud/answer/13464323)

```sh
uv run --with google-auth-oauthlib scripts/connect_question_bank_drive.py "/path/to/desktop-oauth-client.json"
```

Approve read-only Drive access in the browser. The host checks only files linked in drawings and keeps the refresh credential in its private data directory. The host can pick up the connection without a restart.

Use **F** to create a frame for each slide, then **Present**. Frames are ordered top-to-bottom, then left-to-right. Use **← / →**, Page Up/Down, Space, Home/End, or navigation buttons; **Esc** closes. Touch devices can swipe. Slides are immutable SVG snapshots rendered locally with their embedded images and frame clipping; presentation does not change the editable drawing.

If another window saves first, the app fetches the latest revision and automatically reconciles the library. Edits to different sketches merge. Conflicting edits to the same sketch are kept separately with distinct conversations, while the original drawing and conversation stay intact. Host disconnection never silently switches to a browser-only library. **Retry saving** and **Export recovery backup** remain available for errors that require recovery.

## iPad access

With Tailscale connected on the iPad, open [Excalidraw](https://barneys-mac-mini.tail4d76f0.ts.net:10000/system-design/index.html) in Safari. Choose **Share → Add to Home Screen**, keep **Open as Web App** enabled if offered, name it **Excalidraw**, then tap **Add**. The shortcut opens the same hosted drawing library; it is installed separately on each device. See [Apple's iPad instructions](https://support.apple.com/en-gb/guide/ipad/ipad8f1f7a29/27/ipados/27).

The Mac mini must remain awake and reachable through Tailscale. This shortcut does not add offline access. The current build targets Safari and iPadOS 15.4 or later. Presentations support swipes and on-screen previous/next buttons.

## Standalone component

Requires Node 20.19+ or 22.12+, Python 3.10+, and macOS for the native wrapper and subscription CLI adapters.

```sh
npm ci
npm run build
python3 scripts/practice_server.py --host 127.0.0.1
```

Open http://localhost:8095/static/practice/index.html. For access across devices, run one host and proxy port 8095 through Tailscale Serve. Point every device at that same HTTPS address. The host must stay awake. Do not expose this personal server to the public internet: it has no application sign-in and trusts network access.

```sh
tailscale serve --bg http://localhost:8095
```

The server defaults to listening on all interfaces for LAN compatibility; `--host 127.0.0.1` limits access to loopback and the Tailscale proxy. It accepts loopback, private-network and tailnet clients. JSON mutations require a custom header and do not allow cross-origin access.

## Standalone macOS wrapper

The installed combined app is **Excalidraw.app**. See the [parent README](../README.md#installed-mac-app-and-tailnet). These commands build the component wrapper for development.

```sh
SKETCHBOOK_URL='https://your-host.your-tailnet.ts.net/static/practice/index.html' bash mac/build.sh
open "$HOME/Applications/Excalidraw.app"
```

The wrapper uses WKWebView, native file dialogs, dark appearance and normal Mac keyboard shortcuts. Build with Xcode Command Line Tools. It connects to your host; it does not start a second library. The application is locally signed, not notarized. An installed app's URL can be changed with:

```sh
defaults write com.barney.sketchbook.app SketchbookURL 'https://your-host.your-tailnet.ts.net/static/practice/index.html'
```

## Subscription tutors

The tutor uses Hello Interview's **Delivery Framework** as its default coaching rubric:
requirements (~5 minutes), core entities (~2), API/system interface (~5), optional data flow
(~5), high-level design (~10–15), and deep dives (~10). It prioritizes a working design for
the core functional requirements before refining non-functional requirements, uses estimates
when they affect a decision, and gives guidance appropriate to your current stage and selected
focus region. Timings are flexible practice guides. Ask for a different approach or an overall
review whenever useful. This default applies to new questions in existing conversations too.

Install and sign in to the providers' official CLIs **on the host Mac**:

- ChatGPT: `codex login`, using a ChatGPT plan. Default model: GPT-5.6 Luna, low or medium reasoning.
- Claude: `claude auth login`, using a Claude subscription. Default: Sonnet, low or medium effort.
- Gemini: `agy`, using a Google AI subscription. Default: Gemini 3.6 Flash, low or medium. Google's Antigravity CLI replaces the retired personal Gemini CLI.

The adapters invoke these signed-in clients with an environment that excludes API keys. There is no fallback to separately configured API credentials. Provider plan limits and any account-level extra-usage settings still apply. Model availability changes; defaults live in `scripts/tutor.py`. Only the selected provider receives each submitted question and its relevant conversation/diagram context. Existing conversations in provider websites are not imported automatically, and hidden model reasoning is not transferred.

ChatGPT and Claude tools are disabled. Gemini uses Antigravity's sandbox and reads the request's conversation/image files in a dedicated working directory. Antigravity's own permissions still apply; use this as a personal trusted workspace, not a multi-user agent service.

References: [Codex authentication](https://learn.chatgpt.com/docs/auth), [Claude subscription usage](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan), [Antigravity authentication](https://www.antigravity.google/docs/cli/install/), [Antigravity headless mode](https://www.antigravity.google/docs/cli/headless/).

## Data and behavior

Personal data stays in `.local/`, excluded from Git:

- `.local/practice/project.json`: problems, attempts, embedded images, checkpoint deltas and drafts.
- `.local/practice/backups/`: first pre-save snapshot each day.
- `.local/tutor/conversations.sqlite`: shared conversations, checkpoint context and job status.
- `.local/tutor/`: submitted PNGs and local provider diagnostics.

Back up **all of `.local/`**, preferably while the server is stopped. Export all problems includes sketch data; Tutor's Export downloads the visible conversation. A complete migration, including images attached to chats, requires copying `.local/`. Imports get new attempt IDs, so importing a duplicate never mixes its tutor conversation with the original.

Each sketch has an editable title; archived attempts keep their existing identifiers. Legacy entries with matching titles are grouped without changing their attempt IDs or tutor history. Historical bundle/preferences identifiers are retained so the renamed app keeps existing settings.

Saves use optimistic revisions and automatic three-way recovery. A stale editor cannot overwrite another device's changes; conflicting work is retained as a separate drawing.

Deleting a checkpoint removes its changes and rebuilds later incremental checkpoints. A clean-slate checkpoint creates an explicit boundary, so earlier edits cannot reappear through it. Switching checkpoints retains unsaved drafts. Undo restores the most recent deletion until another sketch edit or navigation; daily backups provide additional recovery. Removed attempt conversations remain on disk for recovery. Legacy notes and timing data are preserved in storage/import/export, though their controls are no longer shown.

The historical `/static/practice/` URL and browser storage IDs remain for compatibility. The combined Interview Pad server continues to serve legacy practice URLs in System Design mode.

## Development

```sh
npm run dev
npm run check
npm test
npm run build
python3 -m pip install pytest
python3 -m pytest tests -q
```

Frontend tests cover checkpoint replay, clean-slate boundaries, draft preservation, storage revisions, imports, search and tutor context. Server tests cover persistence, conflicts, input validation, cancellation/retry, cross-provider history and exclusion of future checkpoint conversations. Provider smoke tests require your own signed-in subscriptions.
