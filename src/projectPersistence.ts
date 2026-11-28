import { recoverProject } from './recovery';
import { loadProject, saveProject, storageLocation, StorageConflictError, type Project } from './storage';

export type SavedProjectResult = { project: Project; revision: string; recovered: boolean };
export type RecoveryOptions = {
  /** Freeze editing and return a newer queued snapshot before merging, if any. */
  onConflict?: (attempted: Project) => Project;
  /** Bounded retries still use the host's optimistic revision on every write. */
  maxConflicts?: number;
};

/**
 * Save a whole library, automatically reconciling a stale window without losing
 * either window's drawings. Callers must adopt the returned project, since a
 * conflicting drawing may have been recovered under a new ID.
 */
export async function saveProjectRecovering(
  project: Project,
  expectedRevision: string | null,
  savedProject?: Project,
  options: RecoveryOptions = {},
): Promise<SavedProjectResult> {
  let snapshot = project;
  let revision = expectedRevision;
  let baseline = savedProject;
  let conflicts = 0;
  const maxConflicts = options.maxConflicts ?? 4;
  // A recovery must never switch a disconnected host editor to browser storage.
  const requireHost = storageLocation() === 'host';
  while (true) {
    try {
      const nextRevision = await saveProject(snapshot, revision);
      return { project: snapshot, revision: nextRevision, recovered: conflicts > 0 };
    } catch (error) {
      if (!(error instanceof StorageConflictError) || conflicts >= maxConflicts) throw error;
      conflicts += 1;
      // Consume edits made during the failed request before beginning recovery.
      snapshot = options.onConflict?.(snapshot) ?? snapshot;
      const latest = await loadProject(requireHost);
      if (!latest) throw new Error('The saved library is unavailable. Your open drawing is still available; export a recovery backup and retry.');
      snapshot = recoverProject(snapshot, latest.project, baseline);
      revision = latest.revision;
      baseline = latest.project;
    }
  }
}
