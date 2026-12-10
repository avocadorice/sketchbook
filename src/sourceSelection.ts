import type { Project } from './storage';
import { legacyView, type LegacySelection } from './workspace';

export function drawingLink(page: string, project: Project, selection: LegacySelection, destination: 'editor' | 'contents' = 'editor'): string {
  if (!project.drawingId && !project.problemId) throw new Error('The drawing has no saved identifier.');
  const url = destination === 'contents' ? new URL('./drawing', page) : new URL(page);
  url.search = '';
  url.hash = '';
  if (project.drawingId) url.searchParams.set('drawingId', project.drawingId);
  if (project.problemId) url.searchParams.set('problemId', project.problemId);
  if (selection) {
    const view = legacyView(project, selection);
    if (view !== project && view.draft.id) {
      const draftKind = !selection.savedDraft && project.draft.index === selection.index ? 'draft' : 'saved-draft';
      url.searchParams.set('checkpointId', view.draft.id);
      url.searchParams.set('scene', selection.draft ? draftKind : 'checkpoint');
    }
  }
  return url.href;
}

/** IDs are shared by some checkpoints and their drafts; explicit links select the saved scene kind. */
export function checkpointFromSource(project: Project, id: string | null, scene: string | null = null): LegacySelection {
  if (!id) return null;
  const checkpoint = project.attempt.chapters.findIndex(chapter => chapter.id === id);
  const saved = Object.entries(project.drafts ?? {}).find(([, draft]) => draft.id === id);
  const savedSelection = saved ? { index: saved[0] === 'next' ? null : Number(saved[0]), draft: true } : null;
  if (scene === 'checkpoint') return checkpoint >= 0 ? { index: checkpoint } : null;
  if (scene === 'draft') return null;
  if (scene === 'saved-draft') return savedSelection ? { ...savedSelection, savedDraft: true } : null;
  // Keep the precedence of existing links that did not specify a scene kind.
  if (id === project.draft.id) return null;
  if (checkpoint >= 0) return { index: checkpoint };
  return savedSelection;
}
