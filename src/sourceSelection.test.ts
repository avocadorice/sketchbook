import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkpoint, createAttempt } from './history';
import { organizeProblems } from './problems';
import { checkpointFromSource, drawingLink } from './sourceSelection';
import { tutorContext } from './tutorContext';
import { legacyView } from './workspace';
import type { Project } from './storage';

const scene = (text: string) => ({ elements: [{ id: 'label', type: 'text', text, x: 0, y: 0, width: 20, height: 20 }], backgroundColor: '#ffffff' });
function project(): Project {
  let attempt = createAttempt('Room pooling');
  for (let i = 0; i < 2; i++) {
    attempt = checkpoint(attempt, scene(`checkpoint-${i}`), `Step ${i}`, `notes-${i}`);
    attempt.chapters[i].id = `shared-${i}`;
  }
  return organizeProblems({ drawingId: 'room-pooling', attempt,
    draft: { id: 'shared-0', index: 0, scene: scene('active draft'), title: 'Expanded draft', notes: 'active notes' },
    drafts: {
      '0': { id: 'shared-0', scene: scene('older saved draft'), title: 'Older draft', notes: 'older notes' },
      '1': { id: 'shared-1', scene: scene('second saved draft'), title: 'Second draft', notes: 'second notes' },
      next: { id: 'unfinished', scene: scene('unfinished draft'), title: 'Next', notes: 'next notes' },
    }, files: {} });
}

test('explicit deep links distinguish a checkpoint, active draft and stored draft sharing the same ID', () => {
  const stored = project();
  const before = structuredClone(stored);
  const view = (kind: string) => legacyView(stored, checkpointFromSource(stored, 'shared-0', kind));
  assert.deepEqual(view('checkpoint').draft.scene, scene('checkpoint-0'));
  assert.equal(view('checkpoint').draft.notes, 'notes-0');
  assert.deepEqual(view('draft').draft.scene, scene('active draft'));
  assert.deepEqual(view('saved-draft').draft.scene, scene('older saved draft'));
  assert.equal(view('saved-draft').draft.notes, 'older notes');
  assert.deepEqual(stored, before);
  assert.doesNotMatch(JSON.stringify(tutorContext(view('saved-draft'), null)), /checkpoint-1|second saved draft|unfinished draft/);
});

test('explicit saved-draft links select stored checkpoint drafts and the unfinished draft', () => {
  const stored = project();
  assert.deepEqual(legacyView(stored, checkpointFromSource(stored, 'shared-1', 'checkpoint')).draft.scene, scene('checkpoint-1'));
  assert.deepEqual(legacyView(stored, checkpointFromSource(stored, 'shared-1', 'saved-draft')).draft.scene, scene('second saved draft'));
  assert.deepEqual(legacyView(stored, checkpointFromSource(stored, 'unfinished', 'saved-draft')).draft.scene, scene('unfinished draft'));
});

test('existing deep links keep their prior precedence and missing targets keep the active view', () => {
  const stored = project();
  assert.equal(checkpointFromSource(stored, 'shared-0'), null);
  assert.deepEqual(checkpointFromSource(stored, 'shared-1'), { index: 1 });
  assert.deepEqual(checkpointFromSource(stored, 'unfinished'), { index: null, draft: true });
  assert.equal(checkpointFromSource(stored, null, 'checkpoint'), null);
  assert.equal(checkpointFromSource(stored, 'missing', 'checkpoint'), null);
  assert.equal(checkpointFromSource(stored, 'missing', 'saved-draft'), null);
});

test('a copied drawing link drops transient options and keeps the exact drawing ID', () => {
  const stored = project();
  const url = new URL(drawingLink('http://localhost:8095/static/practice/index.html?new=1&checkpointId=old#other', stored, null));
  assert.equal(url.origin, 'http://localhost:8095');
  assert.equal(url.pathname, '/static/practice/index.html');
  assert.deepEqual([...url.searchParams], [['drawingId', stored.drawingId], ['problemId', stored.problemId]]);
  assert.equal(url.hash, '');
});

test('copied archive links reopen the viewed checkpoint or draft when they share the same ID', () => {
  const stored = project();
  for (const selection of [{ index: 0 }, { index: 0, draft: true }, { index: 0, draft: true, savedDraft: true }, { index: null, draft: true }]) {
    const params = new URL(drawingLink('https://example.test/system-design/index.html', stored, selection, 'contents')).searchParams;
    const reopened = checkpointFromSource(stored, params.get('checkpointId'), params.get('scene'));
    assert.deepEqual(legacyView(stored, reopened).draft.scene, legacyView(stored, selection).draft.scene);
  }
});

test('hosted drawing links locate the contents on the same origin and under the same mount point', () => {
  const stored = project();
  for (const mount of ['/system-design', '/static/practice']) {
    const url = new URL(drawingLink(`https://example.test${mount}/index.html?new=1#menu`, stored, { index: 1 }, 'contents'));
    assert.equal(url.origin, 'https://example.test');
    assert.equal(url.pathname, `${mount}/drawing`);
    assert.deepEqual([...url.searchParams], [['drawingId', stored.drawingId], ['problemId', stored.problemId], ['checkpointId', 'shared-1'], ['scene', 'checkpoint']]);
    assert.equal(url.hash, '');
  }
});
