import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { IDBFactory, IDBObjectStore } from 'fake-indexeddb';
import { createSketchProject, openProblem, shelveProject, startSketch } from './workspace';
import { loadProject, parseImport, saveProject, type Project } from './storage';
import { saveProjectRecovering } from './projectPersistence';

beforeEach(() => { globalThis.indexedDB = new IDBFactory(); });

function library(): Project {
  const first = createSketchProject('First diagram');
  first.draft.scene.elements = [{ id: 'first', text: 'First diagram' }];
  const second = createSketchProject('Second diagram');
  second.draft.scene.elements = [{ id: 'second', text: 'Second diagram' }];
  return { ...first, problems: [...first.problems!, ...second.problems!], past: shelveProject(second) };
}

test('stale sketch switching recovers automatically and opens the requested diagram', async () => {
  const base = library();
  const revision = await saveProject(base, null);
  const remote = structuredClone(base);
  remote.draft.notes = 'Another window edited the first drawing';
  await saveProject(remote, revision);
  const requested = openProblem(base, 0);
  const result = await saveProjectRecovering(requested, revision, base);
  assert.equal(result.recovered, true);
  assert.equal(result.project.drawingId, requested.drawingId);
  assert.equal(result.project.draft.scene.elements[0].text, 'Second diagram');
  assert.equal(result.project.past?.length, 1);
  assert.equal(result.project.past?.[0].drawingId, base.drawingId);
  assert.equal(result.project.past?.[0].draft.notes, remote.draft.notes);
  assert.deepEqual(await loadProject(), { project: parseImport(JSON.stringify(result.project)), revision: result.revision });
});

test('creating a drawing from a stale window keeps the latest previous drawing and its images', async () => {
  const base = library();
  const revision = await saveProject(base, null);
  const remote = structuredClone(base);
  remote.draft.scene.elements.push({ id: 'image', type: 'image', fileId: 'photo' });
  remote.files.photo = { id: 'photo', mimeType: 'image/png', dataURL: 'data:image/png;base64,AA==', created: 1 } as Project['files'][string];
  await saveProject(remote, revision);

  const fresh = startSketch(base);
  const { project } = await saveProjectRecovering(fresh, revision, base);
  assert.equal(project.drawingId, fresh.drawingId);
  assert.deepEqual(project.draft.scene.elements, []);
  const previous = project.past!.find(entry => entry.drawingId === base.drawingId);
  assert.deepEqual(previous?.draft, remote.draft);
  assert.deepEqual(project.files, remote.files);
  assert.equal(project.past?.length, 2);
});

test('unsaved local edits and different remote edits both survive automatic recovery', async () => {
  const base = library();
  const revision = await saveProject(base, null);
  const remote = openProblem(structuredClone(base), 0);
  remote.draft.notes = 'Remote second drawing notes';
  await saveProject(remote, revision);
  const local = structuredClone(base);
  local.draft.scene.elements.push({ id: 'local', text: 'Still drawing in this window' });
  const result = await saveProjectRecovering(local, revision, base);
  assert.equal(result.project.drawingId, base.drawingId);
  assert.deepEqual(result.project.draft.scene, local.draft.scene);
  assert.equal(result.project.past?.[0].drawingId, remote.drawingId);
  assert.equal(result.project.past?.[0].draft.notes, remote.draft.notes);
  assert.equal(result.project.problems?.length, 2);
});

test('latest queued edits are consumed before recovery, preserving both conflicting canvases and images', async () => {
  const base = createSketchProject('Architecture');
  const revision = await saveProject(base, null);
  const remote = structuredClone(base);
  remote.draft.scene.elements = [{ id: 'remote', text: 'Remote architecture' }];
  await saveProject(remote, revision);
  const attempted = structuredClone(base);
  attempted.draft.scene.elements = [{ id: 'early', text: 'Early edit' }];
  const queued = structuredClone(attempted);
  queued.draft.scene.elements.push({ id: 'latest', type: 'image', fileId: 'photo' });
  queued.files.photo = { id: 'photo', mimeType: 'image/png', dataURL: 'data:image/png;base64,AA==', created: 1 } as Project['files'][string];
  let conflicts = 0;
  const result = await saveProjectRecovering(attempted, revision, base, { onConflict: snapshot => {
    assert.equal(snapshot, attempted);
    conflicts += 1;
    return queued;
  } });
  assert.equal(conflicts, 1);
  assert.notEqual(result.project.drawingId, base.drawingId);
  assert.deepEqual(result.project.draft.scene, queued.draft.scene);
  assert.deepEqual(result.project.files, queued.files);
  assert.equal(result.project.past?.[0].drawingId, base.drawingId);
  assert.deepEqual(result.project.past?.[0].draft.scene, remote.draft.scene);
  assert.deepEqual(queued.draft.scene.elements.map(element => element.id), ['early', 'latest']);
});

test('ordinary storage failures are surfaced without a recovery or replacement write', async context => {
  const base = library();
  const revision = await saveProject(base, null);
  const original = await loadProject();
  const local = structuredClone(base); local.draft.notes = 'Unsaved work';
  const put = context.mock.method(IDBObjectStore.prototype, 'put', () => { throw new DOMException('Full storage', 'QuotaExceededError'); });
  let recovered = false;
  await assert.rejects(saveProjectRecovering(local, revision, base, { onConflict: snapshot => { recovered = true; return snapshot; } }), { name: 'QuotaExceededError' });
  put.mock.restore();
  assert.equal(recovered, false);
  assert.deepEqual(await loadProject(), original);
});

test('repeated host races retry with fresh revisions without duplicating recovered canvases', async context => {
  const base = createSketchProject('Architecture');
  const local = structuredClone(base); local.draft.notes = 'Local architecture';
  const remote = structuredClone(base); remote.draft.notes = 'Remote architecture';
  let saved = { project: remote, revision: 'r1' };
  let writes = 0;
  const host = { 'X-Nexo-Practice-Store': 'host' };
  context.mock.method(globalThis, 'fetch', async (_url: unknown, init?: RequestInit) => {
    if (!init?.method || init.method === 'GET') return Response.json(saved, { headers: host });
    const body = JSON.parse(String(init.body)) as { project: Project; expected_revision: string | null };
    writes += 1;
    if (writes === 2) {
      // Another save lands after the first recovery read and before its PUT.
      saved = { project: { ...saved.project, draft: { ...saved.project.draft, notes: 'Newest remote architecture' } }, revision: 'r2' };
    }
    if (body.expected_revision !== saved.revision) return Response.json({}, { status: 409, headers: host });
    saved = { project: body.project, revision: `r${writes + 1}` };
    return Response.json({ revision: saved.revision }, { headers: host });
  });
  globalThis.window = { location: { href: 'http://localhost/system-design/index.html' } } as never;
  context.after(() => { delete (globalThis as { window?: unknown }).window; });
  await loadProject();
  const result = await saveProjectRecovering(local, 'r0', base);
  assert.equal(writes, 3);
  assert.equal(result.project.problems?.length, 2);
  assert.equal(result.project.past?.length, 1);
  assert.equal(result.project.draft.notes, 'Local architecture');
  assert.equal(result.project.past?.[0].draft.notes, 'Newest remote architecture');
  assert.equal(result.project.past?.[0].drawingId, base.drawingId);
  assert.notEqual(result.project.drawingId, base.drawingId);
});

test('host disconnection during recovery cannot save a divergent browser library', async context => {
  const base = createSketchProject('Architecture');
  const host = { 'X-Nexo-Practice-Store': 'host' };
  let reads = 0;
  context.mock.method(globalThis, 'fetch', async (_url: unknown, init?: RequestInit) => {
    if (init?.method === 'PUT') return Response.json({}, { status: 409, headers: host });
    if (++reads === 1) return Response.json({ project: base, revision: 'r1' }, { headers: host });
    throw new TypeError('Host offline');
  });
  globalThis.window = { location: { href: 'http://localhost/system-design/index.html' } } as never;
  context.after(() => { delete (globalThis as { window?: unknown }).window; });
  await loadProject();
  const local = structuredClone(base); local.draft.notes = 'Open work';
  await assert.rejects(saveProjectRecovering(local, 'r0', base), /host Mac is not reachable/i);
  assert.deepEqual(await indexedDB.databases(), []);
  assert.equal(local.draft.notes, 'Open work');
});
