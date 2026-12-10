import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from question_bank_codex import codex_backlinks


THREAD = '01a17e5d-23c9-7632-ba1e-f43c55095cd4'
ARCHIVED = '01a17e5d-23c9-7632-ba1e-f43c55095cd5'
SUBAGENT = '01a17e5d-23c9-7632-ba1e-f43c55095cd6'
ORIGIN = 'https://example.tail.ts.net:10000'
DRAWINGS = [{'drawingId': ident} for ident in ('first-drawing', 'other-drawing', 'archived-drawing', 'file-drawing')]


def message(text, role='user'):
    return {'type': 'response_item', 'payload': {
        'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}],
    }}


def rollout(home, ident, *records, folder='sessions', **metadata):
    path = home / folder / '2026/12/08' / f'rollout-2026-12-08T12-00-00-{ident}.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    first = {'type': 'session_meta', 'payload': {'id': ident, **metadata}}
    path.write_text(''.join(json.dumps(entry) + '\n' for entry in (first, *records)))
    return path


def test_visible_messages_link_only_explicit_drawing_references(tmp_path):
    rollout(tmp_path, THREAD, message(f'Use [the drawing]({ORIGIN}/system-design/index.html?problemId=problem&amp;drawingId=first-drawing).'),
            message('Also related: {"drawingId": "other-drawing"}', 'assistant'),
            message('Random UUID-like token archived-drawing and file-drawing'),
            message('https://unrelated.test/system-design/index.html?drawingId=archived-drawing'),
            message('/not-excalidraw?drawingId=file-drawing'),
            message('?drawingId=archived-drawing'),
            message('https://example.tail.ts.net:10000/?mode=questions&drawingId=archived-drawing'),
            message('/system-design/index.html?drawingId=archived-drawing&drawingId=file-drawing'),
            message('/system-design/index.html?drawingId=&drawingId=archived-drawing'),
            message('drawing_id=file-drawing', 'developer'),
            {'type': 'response_item', 'payload': {'type': 'function_call_output', 'output': 'drawing_id=file-drawing'}})
    rollout(tmp_path, SUBAGENT, message('drawing ID is archived-drawing'), source={'subagent': {}}, thread_source='subagent')
    (tmp_path / 'session_index.jsonl').write_text(json.dumps({'id': THREAD, 'thread_name': '  Delivery\n map\u0000  '}) + '\n')
    results = codex_backlinks(DRAWINGS, tmp_path, origins=(ORIGIN,))
    source = {'kind': 'codex', 'label': 'Delivery map', 'url': f'codex://threads/{THREAD}', 'text': f'Delivery map {THREAD}'}
    assert results == {'first-drawing': [source], 'other-drawing': [source]}


def test_reader_links_are_backlinks_from_the_known_host_or_relative_path(tmp_path):
    rollout(tmp_path, THREAD, message(f'{ORIGIN}/system-design/drawing?drawingId=first-drawing'),
            message('/static/practice/drawing?drawingId=other-drawing'),
            message('https://unrelated.test/system-design/drawing?drawingId=archived-drawing'))
    results = codex_backlinks(DRAWINGS, tmp_path, origins=(ORIGIN,))
    assert set(results) == {'first-drawing', 'other-drawing'}


def test_archive_event_messages_and_exact_file_reference(tmp_path):
    path = '/absolute/path/My Diagram.excalidraw'
    rollout(tmp_path, ARCHIVED, {'type': 'event_msg', 'payload': {'type': 'agent_message',
            'message': 'Use /static/practice/index.html?drawingId=archived-drawing and [export](</absolute/path/My%20Diagram.excalidraw>).'}},
            folder='archived_sessions')
    rollout(tmp_path, THREAD, message(f'Similar but different: /prefix{path} and {path}.bak'))
    result = codex_backlinks(DRAWINGS, tmp_path, drawing_paths={path: 'file-drawing'})
    for ident in ('archived-drawing', 'file-drawing'):
        assert [item['url'] for item in result[ident]] == [f'codex://threads/{ARCHIVED}']


def test_compressed_codex_archives_are_searchable(tmp_path):
    zstd = shutil.which('zstd') or shutil.which('zstd', path='/opt/homebrew/bin:/usr/local/bin')
    if not zstd:
        pytest.skip('zstd is not installed')
    original = rollout(tmp_path, ARCHIVED, message('drawingId: archived-drawing'), folder='archived_sessions')
    path = original.rename(original.with_name(f'{original.stem}_{THREAD}.jsonl'))
    subprocess.run([zstd, '-q', '--rm', '--', str(path)], check=True)
    assert not path.exists()
    sources = codex_backlinks(DRAWINGS, tmp_path)['archived-drawing']
    assert [item['url'] for item in sources] == [f'codex://threads/{ARCHIVED}']


def test_cache_rechecks_growing_rollouts_and_additions_to_drawing_list(tmp_path):
    path = rollout(tmp_path, THREAD, message('drawing ID first-drawing'), message('drawing ID other-drawing'))
    # Partial writes should not hide earlier complete records.
    path.write_text(path.read_text() + '{partial-with-drawing')
    assert set(codex_backlinks(DRAWINGS[:1], tmp_path)) == {'first-drawing'}
    assert set(codex_backlinks(DRAWINGS, tmp_path)) == {'first-drawing', 'other-drawing'}
    path.write_text(path.read_text() + '\n' + json.dumps(message('drawing ID archived-drawing')) + '\n')
    assert set(codex_backlinks(DRAWINGS, tmp_path)) == {'first-drawing', 'other-drawing', 'archived-drawing'}
    path.unlink()
    assert codex_backlinks(DRAWINGS, tmp_path) == {}


def test_rejects_rollout_symlinks_and_mismatched_session_id(tmp_path):
    target = rollout(tmp_path / 'outside', THREAD, message('drawing ID first-drawing'))
    sessions = tmp_path / 'codex' / 'sessions'
    sessions.mkdir(parents=True)
    (sessions / target.name).symlink_to(target)
    wrong_name = target.name.replace(THREAD, ARCHIVED)
    (sessions / wrong_name).write_bytes(target.read_bytes())
    assert codex_backlinks(DRAWINGS, tmp_path / 'codex') == {}
