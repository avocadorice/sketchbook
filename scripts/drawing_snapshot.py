"""Read one saved Excalidraw scene without opening it in the editable workspace."""

from __future__ import annotations

from base64 import b64decode
from binascii import Error as DecodeError
from urllib.parse import unquote_to_bytes


SCENE_KINDS = {'checkpoint', 'draft', 'saved-draft'}
IMAGE_TYPES = {
    'image/apng', 'image/avif', 'image/bmp', 'image/gif', 'image/jfif',
    'image/jpeg', 'image/png', 'image/svg+xml', 'image/vnd.microsoft.icon',
    'image/webp', 'image/x-icon',
}


def replay_checkpoint(chapters: list[dict], position: int) -> dict:
    """Match the editor history replay, including resets and partial layer orders."""
    elements = {}
    background = '#ffffff'
    for chapter in chapters[:position + 1]:
        if chapter.get('reset'):
            elements.clear()
            background = '#ffffff'
        delta = chapter['delta']
        for ident in delta['removed']:
            elements.pop(ident, None)
        for change in delta['changed']:
            current = elements.get(change['id'])
            if current is None:
                continue
            for key in change['unset']:
                current.pop(key, None)
            current.update(change['set'])
        for element in delta['added']:
            ident = element['id']
            elements.pop(ident, None)
            elements[ident] = dict(element)
        if 'order' in delta:
            requested = [ident for ident in delta['order'] if ident in elements]
            known = set(requested)
            ordered = iter(requested)
            identities = [next(ordered) if ident in known else ident for ident in elements]
            elements = {ident: elements[ident] for ident in identities}
        background = delta.get('backgroundColor', background)
    return {'elements': list(elements.values()), 'backgroundColor': background}


def select_scene(entry: dict, checkpoint_id: str | None, kind: str | None) -> tuple[str, dict, dict] | None:
    draft = entry['draft']
    if not checkpoint_id or (kind in (None, 'draft') and draft.get('id') == checkpoint_id):
        return 'draft', draft, draft['scene']
    if kind in (None, 'checkpoint'):
        chapters = entry['attempt']['chapters']
        for position, chapter in enumerate(chapters):
            if chapter.get('id') == checkpoint_id:
                return 'checkpoint', chapter, replay_checkpoint(chapters, position)
    if kind in (None, 'saved-draft'):
        active_key = 'next' if draft.get('index') is None else str(draft['index'])
        for key, page in entry.get('drafts', {}).items():
            if page.get('id') == checkpoint_id:
                if kind is None and key == active_key:
                    return 'draft', draft, draft['scene']
                return 'saved-draft', page, page['scene']
    return None


def drawing_snapshot(saved: dict | None, drawing_id: str, checkpoint_id: str | None, kind: str | None) -> dict | None:
    if not saved:
        return None
    project = saved['project']
    entries = [project, *project.get('past', [])]
    entry = next((item for item in entries if item.get('drawingId') == drawing_id), None)
    if entry is None:
        return None
    selection = select_scene(entry, checkpoint_id, kind)
    if selection is None:
        return None
    selected_kind, page, scene = selection
    elements = [element for element in scene['elements'] if not element.get('isDeleted')]
    file_ids = {element['fileId'] for element in elements if isinstance(element.get('fileId'), str)}
    stored_files = project['files']
    files = {ident: stored_files[ident] for ident in sorted(file_ids) if ident in stored_files}
    problem_id = entry.get('problemId')
    problem = next((item for item in project.get('problems', []) if item.get('id') == problem_id), {})
    snapshot = {
        'drawingId': drawing_id,
        'title': entry['attempt'].get('prompt') or problem.get('title') or 'Untitled sketch',
        'sceneKind': selected_kind,
        'scene': {'elements': elements, 'backgroundColor': scene['backgroundColor']},
        'files': files,
    }
    for key, value in (
        ('problemId', problem_id), ('checkpointId', page.get('id')),
        ('sceneTitle', page.get('title')), ('sceneNotes', page.get('notes')),
    ):
        if isinstance(value, str) and value:
            snapshot[key] = value
    return snapshot


def drawing_image(snapshot: dict, file_id: str) -> tuple[str, bytes] | None:
    """Decode a referenced, recognized image without exposing any other stored files."""
    file = snapshot['files'].get(file_id)
    if not file or not isinstance(file.get('dataURL'), str):
        return None
    header, separator, data = file['dataURL'].partition(',')
    if not separator or not header.startswith('data:'):
        return None
    mime, *parameters = header[5:].lower().split(';')
    if mime not in IMAGE_TYPES:
        return None
    try:
        decoded = unquote_to_bytes(data)
        return mime, b64decode(decoded, validate=True) if 'base64' in parameters else decoded
    except DecodeError:
        return None
