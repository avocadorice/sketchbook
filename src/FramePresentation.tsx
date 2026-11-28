import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { exportToSvg } from '@excalidraw/excalidraw';
import type { ExcalidrawElement } from '@excalidraw/excalidraw/element/types';
import type { AppState, BinaryFiles, ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types';
import { initialPresentationSlide, presentationFrames, presentationKey, presentationSlide, presentationSwipe } from './presentationModel';
import './frame-presentation.css';

export type PresentationSnapshot = {
  elements: ExcalidrawElement[];
  files: BinaryFiles;
  appState: Pick<AppState, 'viewBackgroundColor' | 'theme' | 'selectedElementIds'>;
};

/** Capture plain scene data only; live editor state contains DOM nodes and callbacks. */
export function capturePresentation(api: ExcalidrawImperativeAPI): PresentationSnapshot {
  const state = api.getAppState();
  return structuredClone({
    elements: api.getSceneElements().filter(element => !element.isDeleted),
    files: api.getFiles(),
    appState: { viewBackgroundColor: state.viewBackgroundColor, theme: state.theme, selectedElementIds: state.selectedElementIds },
  });
}

/** Render immutable, clipped frame exports, so presentation navigation never edits the drawing. */
export function FramePresentation({ snapshot, onClose }: { snapshot: PresentationSnapshot; onClose: () => void }) {
  const frames = useMemo(() => presentationFrames(snapshot.elements), [snapshot]);
  const [index, setIndex] = useState(() => initialPresentationSlide(frames, snapshot.elements, snapshot.appState.selectedElementIds));
  const [image, setImage] = useState<{ id: string; url: string }>();
  const [error, setError] = useState('');
  const root = useRef<HTMLDivElement>(null);
  const previousFocus = useRef<HTMLElement | null>(document.activeElement instanceof HTMLElement ? document.activeElement : null);
  const touchStart = useRef<{ x: number; y: number }>();
  const cache = useRef(new Map<string, Promise<string>>());
  const close = useRef(onClose); close.current = onClose;
  const frame = frames[index];
  const move = (action: 'previous' | 'next') => setIndex(current => presentationSlide(current, action, frames.length));

  useEffect(() => {
    root.current?.focus();
    const keydown = (event: KeyboardEvent) => {
      // The underlying drawing must not receive edits while slides are open.
      event.stopImmediatePropagation();
      const action = presentationKey(event.key);
      if (action) {
        event.preventDefault();
        if (action === 'close') close.current();
        else setIndex(current => presentationSlide(current, action, frames.length));
      } else if (event.key === 'Tab') {
        const buttons = Array.from(root.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || []);
        const current = buttons.indexOf(document.activeElement as HTMLButtonElement);
        if (!buttons.length) return;
        event.preventDefault();
        const next = (current + (event.shiftKey ? -1 : 1) + buttons.length) % buttons.length;
        buttons[next].focus();
      }
    };
    window.addEventListener('keydown', keydown, true);
    return () => {
      window.removeEventListener('keydown', keydown, true);
      previousFocus.current?.focus();
    };
  }, [frames.length]);

  useEffect(() => {
    let active = true;
    setError('');
    if (!frame) return;
    let result = cache.current.get(frame.id);
    if (!result) {
      const rendered: Promise<string> = exportToSvg({
        elements: snapshot.elements.filter(element => !element.isDeleted),
        files: snapshot.files,
        exportingFrame: frame,
        exportPadding: 0,
        appState: {
          viewBackgroundColor: snapshot.appState.viewBackgroundColor,
          exportBackground: true,
          exportWithDarkMode: snapshot.appState.theme === 'dark',
          exportEmbedScene: false,
          frameRendering: { enabled: true, name: false, outline: false, clip: true },
        },
      }).then((svg: SVGSVGElement) => URL.createObjectURL(new Blob([svg.outerHTML], { type: 'image/svg+xml' })));
      cache.current.set(frame.id, rendered);
      result = rendered;
    }
    void result.then(url => { if (active) setImage({ id: frame.id, url }); }).catch(cause => {
      cache.current.delete(frame.id);
      if (active) setError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => { active = false; };
  }, [snapshot, frame]);

  useEffect(() => () => {
    for (const pending of cache.current.values()) void pending.then(URL.revokeObjectURL, () => {});
    cache.current.clear();
  }, []);

  return createPortal(<div ref={root} className="frame-presentation" role="dialog" aria-modal="true" aria-label="Excalidraw presentation" tabIndex={-1}>
    <div className="frame-presentation-stage"
      onTouchStart={event => {
        const point = event.touches.length === 1 ? event.touches[0] : null;
        touchStart.current = point ? { x: point.clientX, y: point.clientY } : undefined;
      }}
      onTouchEnd={event => {
        const point = event.changedTouches[0], start = touchStart.current; touchStart.current = undefined;
        if (!start || !point) return;
        const action = presentationSwipe(start, { x: point.clientX, y: point.clientY });
        if (action) move(action);
      }}>
      {frame && image?.id === frame.id && !error && <img src={image.url} alt={frame.name || `Slide ${index + 1}`} draggable={false} />}
      {error ? <p className="frame-presentation-message" role="alert">This slide could not render. {error}</p>
        : !frame ? <p className="frame-presentation-message">Add a frame around each slide with the F tool, then present.</p>
        : image?.id !== frame.id && <p className="frame-presentation-message" role="status">Opening slide…</p>}
    </div>
    <footer className="frame-presentation-controls">
      <span className="frame-presentation-title" aria-live="polite">{frames.length ? `${index + 1} / ${frames.length}${frame.name ? ` · ${frame.name}` : ''}` : 'No frames yet'}</span>
      <button type="button" disabled={index === 0 || !frames.length} onClick={() => move('previous')} aria-label="Previous slide" title="Previous slide (←)">←</button>
      <button type="button" disabled={index >= frames.length - 1} onClick={() => move('next')} aria-label="Next slide" title="Next slide (→)">→</button>
      <button type="button" onClick={onClose} title="Close presentation (Esc)">Close</button>
    </footer>
  </div>, document.body);
}
