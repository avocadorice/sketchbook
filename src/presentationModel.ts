import type { ExcalidrawElement, ExcalidrawFrameLikeElement } from '@excalidraw/excalidraw/element/types';

/** Match canvas reading order: top to bottom, then left to right within a row. */
export function presentationFrames(elements: readonly ExcalidrawElement[]): ExcalidrawFrameLikeElement[] {
  return elements.filter((element): element is ExcalidrawFrameLikeElement =>
    !element.isDeleted && (element.type === 'frame' || element.type === 'magicframe')
      && Number.isFinite(element.x) && Number.isFinite(element.y)
      && Number.isFinite(element.width) && element.width > 0
      && Number.isFinite(element.height) && element.height > 0,
  ).sort((a, b) => a.y - b.y || a.x - b.x);
}

/** Start at the selected frame, including when its content is selected instead. */
export function initialPresentationSlide(
  frames: readonly ExcalidrawFrameLikeElement[],
  elements: readonly ExcalidrawElement[],
  selectedElementIds: Readonly<Record<string, boolean>>,
): number {
  const selectedFrames = new Set(elements.filter(element => !element.isDeleted && selectedElementIds[element.id])
    .flatMap(element => [element.id, ...(element.frameId ? [element.frameId] : [])]));
  return Math.max(0, frames.findIndex(frame => selectedFrames.has(frame.id)));
}

export type PresentationAction = 'previous' | 'next' | 'first' | 'last' | 'close';

export function presentationKey(key: string): PresentationAction | undefined {
  if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(key)) return 'previous';
  if (['ArrowRight', 'ArrowDown', 'PageDown', ' '].includes(key)) return 'next';
  if (key === 'Home') return 'first';
  if (key === 'End') return 'last';
  if (key === 'Escape') return 'close';
}

export function presentationSlide(index: number, action: Exclude<PresentationAction, 'close'>, count: number): number {
  const last = Math.max(0, count - 1);
  if (action === 'first') return 0;
  if (action === 'last') return last;
  return Math.max(0, Math.min(last, index + (action === 'next' ? 1 : -1)));
}

/** Ignore taps and vertical reading gestures; a deliberate horizontal swipe changes slide. */
export function presentationSwipe(start: { x: number; y: number }, end: { x: number; y: number }): 'next' | 'previous' | undefined {
  const dx = end.x - start.x, dy = end.y - start.y;
  if (Math.abs(dx) < 45 || Math.abs(dx) <= Math.abs(dy) * 1.5) return;
  return dx < 0 ? 'next' : 'previous';
}
