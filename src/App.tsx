import { useCallback, useEffect, useRef, useState } from "react";
import { Excalidraw, Footer, MainMenu, restoreElements } from "@excalidraw/excalidraw";
import type { ExcalidrawElement } from "@excalidraw/excalidraw/element/types";
import type { AppState, BinaryFiles, ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";
import { normalizeScene, type Scene } from "./history";
import { loadProject, parseImport, storageLocation, type Project } from "./storage";
import { saveProjectRecovering } from "./projectPersistence";
import { tutorContext, tutorConversationContext, type Focus } from "./tutorContext";
import { organizeProblems, renameProblem } from "./problems";
import { captureViewport, visibleRegions, screenToScene, sceneToScreen, type View } from "./viewport";
import { createSketchProject, isSketchProject, legacyView, openProblem, shelveProject, startSketch, type LegacySelection } from "./workspace";
import { checkpointFromSource, drawingLink } from './sourceSelection';
import { LegacyHistory } from "./LegacyHistory";

import { findYoutubeVideos } from "../../shared/studyVideoUrl";
import { TutorMarkdown } from "../../shared/TutorMarkdown";
import { TutorPanel } from "./TutorPanel";
import { TutorPaneResizer, useTutorPaneLayout } from "./TutorPaneResizer";
import { tutorDividerWidth } from "./tutorPaneLayout";
import { ProblemPaneResizer, useProblemPaneLayout } from "./ProblemPaneResizer";
import { problemDividerWidth } from "./problemPaneLayout";
import { Feedback } from '../../src/Feedback';
import { FramePresentation, capturePresentation, type PresentationSnapshot } from './FramePresentation';

function sourceFromLocation() {
  const params = new URLSearchParams(location.search);
  return { newDrawing: params.get('new') === '1', drawingId: params.get('drawingId'), problemId: params.get('problemId'),
    checkpointId: params.get('checkpointId'), scene: params.get('scene') };
}

async function copyLinkText(link: string | Promise<string>): Promise<boolean> {
  const clipboard = navigator.clipboard;
  if (!clipboard) return false;
  try {
    if (typeof link === 'string') await clipboard.writeText(link);
    else if (clipboard.write && typeof ClipboardItem !== 'undefined') {
      // WebKit needs the clipboard request to begin during the click, even if a save is pending.
      const text = link.then(url => new Blob([url], { type: 'text/plain' }));
      void text.catch(() => {});
      await clipboard.write([new ClipboardItem({ 'text/plain': text })]);
    } else return false;
    return true;
  } catch { return false; }
}

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);
function sceneFrom(elements: readonly ExcalidrawElement[], state: AppState): Scene {
  return normalizeScene({
    elements: elements.filter(element => !element.isDeleted).map(element => {
      const { version, versionNonce, updated, index, ...content } = element;
      return JSON.parse(JSON.stringify(content));
    }),
    backgroundColor: state.viewBackgroundColor,
  });
}
function canvasElements(scene: Scene): ExcalidrawElement[] {
  const ids = new Set(scene.elements.map(element => element.id));
  const elements = scene.elements.map(element => {
    const copy = structuredClone(element);
    // An earlier chapter can remove a box that later arrows or text were attached to.
    for (const field of ["containerId", "frameId"]) if (copy[field] && !ids.has(String(copy[field]))) copy[field] = null;
    for (const field of ["startBinding", "endBinding"]) {
      const binding = copy[field] as { elementId?: string } | undefined;
      if (binding?.elementId && !ids.has(binding.elementId)) copy[field] = null;
    }
    if (Array.isArray(copy.boundElements)) copy.boundElements = copy.boundElements.filter(item => ids.has(item.id));
    return copy;
  });
  return restoreElements(elements as unknown as ExcalidrawElement[], null, { repairBindings: true });
}

export function App(): React.JSX.Element {
  const [loaded, setLoaded] = useState<{ project: Project; revision: string | null }>();
  const [error, setError] = useState("");
  const [sourceNotice, setSourceNotice] = useState("");
  useEffect(() => { void loadProject().then(async value => {
    const source = sourceFromLocation();
    if (source.newDrawing) {
      const project = value ? startSketch(organizeProblems(value.project)) : createSketchProject();
      setLoaded(await saveProjectRecovering(project, value?.revision ?? null, value?.project));
      return;
    }
    if (!value) { setLoaded({ project: createSketchProject(), revision: null }); return; }
    let project = organizeProblems(value.project);
    if (source.drawingId || source.problemId) {
      const matches = (entry: Pick<Project, 'drawingId' | 'problemId'>) => source.drawingId ? entry.drawingId === source.drawingId : entry.problemId === source.problemId;
      if (!matches(project)) {
        const position = project.past?.findIndex(matches) ?? -1;
        if (position >= 0) project = openProblem(project, position);
        else setSourceNotice('That saved sketch is no longer in your library.');
      }
    }
    if (same(project, value.project)) setLoaded({ project, revision: value.revision });
    else setLoaded(await saveProjectRecovering(project, value.revision, value.project));
  }).catch(error => setError(String(error))); }, []);
  if (error) return <main className="load-error"><h1>Excalidraw could not open</h1><p role="alert">{error}</p><p>Your saved drawings are kept on disk.</p><button onClick={() => location.reload()}>Retry</button></main>;
  if (!loaded) return <main className="load-error">Opening Excalidraw…</main>;
  return <Practice initial={loaded.project} initialRevision={loaded.revision} sourceNotice={sourceNotice} />;
}

function Practice({ initial, initialRevision, sourceNotice }: {
  initial: Project; initialRevision: string | null; sourceNotice: string;
}): React.JSX.Element {
  const api = useRef<ExcalidrawImperativeAPI | null>(null);
  const [showDetails, setShowDetails] = useState(false);
  const [showTutor, setShowTutor] = useState(() => localStorage.getItem("practice-tutor-pane") === "visible");
  const tutorLayout = useTutorPaneLayout(showDetails, problemDividerWidth, showTutor);
  const problemLayout = useProblemPaneLayout(tutorLayout.workspaceRef);
  const [presentation, setPresentation] = useState<PresentationSnapshot | null>(null);
  const [legacySelection, setLegacySelection] = useState<LegacySelection>(() => {
    const source = sourceFromLocation();
    return source.newDrawing ? null : checkpointFromSource(initial, source.checkpointId, source.scene);
  });
  const viewing = useRef(initial);
  const [focuses, setFocuses] = useState<Focus[]>([]);
  const [view, setView] = useState<View>({ scrollX: 0, scrollY: 0, zoom: 1, width: 1, height: 1 });
  const [focusing, setFocusing] = useState(false);
  const focusStart = useRef<{ x: number; y: number } | null>(null);
  const [focusScreen, setFocusScreen] = useState<Focus | null>(null);
  const drawingBox = useRef<HTMLElement>(null);
  const [project, setProject] = useState(initial);
  const current = useRef(initial);
  const revision = useRef(initialRevision);
  const savedProject = useRef(initial);
  const pending = useRef<Project | null>(null);
  const writer = useRef<Promise<Project> | null>(null);
  const failure = useRef<Error | null>(null);
  const hosted = storageLocation() === "host";
  const savedLabel = hosted ? "Saved on the host Mac" : "Saved in this browser";
  const [saveStatus, setSaveStatus] = useState(savedLabel);
  const [saveError, setSaveError] = useState("");
  const [importError, setImportError] = useState("");
  const [busy, setBusy] = useState(false);
  const [canvasKey, setCanvasKey] = useState(0);
  const [message, setMessage] = useState(sourceNotice);
  const [copyableLink, setCopyableLink] = useState('');
  const [feedbackRequest, setFeedbackRequest] = useState<{ tab: "new" | "queue"; returnFocus?: HTMLElement | null } | null>(null);
  const importFile = useRef<HTMLInputElement>(null);
  const queuedVideos = useRef(new Set<string>());
  const loadingCanvas = useRef(false);
  const operationPending = useRef(false);


  useEffect(() => {
    const warn = (event: BeforeUnloadEvent): void => { if (writer.current || failure.current) { event.preventDefault(); event.returnValue = ""; } };
    window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const persist = useCallback((next: Project): Promise<Project> => {
    pending.current = next;
    setSaveStatus("Saving…");
    if (writer.current) return writer.current;
    const write = async (): Promise<Project> => {
      let recovering = false;
      let result = next;
      try {
        while (pending.current) {
          const snapshot = pending.current; pending.current = null;
          let recoveryOrigin = snapshot;
          let firstConflict = true;
          const saved = await saveProjectRecovering(snapshot, revision.current, savedProject.current, {
            onConflict: attempted => {
              recovering = true; loadingCanvas.current = true; setBusy(true);
              const latest = pending.current ?? attempted;
              if (firstConflict) { recoveryOrigin = latest; firstConflict = false; }
              pending.current = null;
              return latest;
            },
          });
          revision.current = saved.revision; savedProject.current = saved.project;
          result = saved.project;
          if (saved.recovered) {
            // Adopt the merged library, including any new recovered drawing IDs.
            // Navigation callers also use this result instead of their stale input.
            if (saved.project.drawingId !== recoveryOrigin.drawingId) {
              // Keep an unsent question with the recovered drawing and its new thread.
              try {
                const oldKey = `sketchbook-question-${recoveryOrigin.drawingId ?? 'new'}`;
                const newKey = `sketchbook-question-${saved.project.drawingId ?? 'new'}`;
                const question = localStorage.getItem(oldKey);
                if (question && !localStorage.getItem(newKey)) localStorage.setItem(newKey, question);
              } catch { /* Browser preferences may be unavailable; the original key stays intact. */ }
            }
            loadCanvas(saved.project);
            setMessage('Saved. Changes from other windows have been preserved.');
          }
        }
        failure.current = null; setSaveError(""); setSaveStatus(savedLabel);
        return result;
      } catch (error) {
        failure.current = error instanceof Error ? error : new Error(String(error));
        setSaveError(failure.current.message); setSaveStatus("Not saved");
        pending.current = null;
        if (recovering) loadingCanvas.current = false;
        throw failure.current;
      } finally {
        writer.current = null;
        if (recovering) setBusy(false);
      }
    };
    writer.current = write(); return writer.current;
  }, []);
  const change = useCallback((next: Project): void => {
    if (!isSketchProject(current.current)) return;
    current.current = next; setProject(next); setMessage(""); setImportError("");
    void persist(next).catch(() => { /* The visible save error keeps the draft available. */ });
  }, [persist]);
  useEffect(() => { localStorage.setItem("practice-tutor-pane", showTutor ? "visible" : "hidden"); }, [showTutor]);
  useEffect(() => {
    const key = (e: KeyboardEvent): void => {
      if ((e.target as HTMLElement)?.closest('input,textarea,select,[contenteditable=true]')) return;
      if (e.key === "Escape") { focusStart.current = null; setFocusScreen(null); setFocusing(false); return; }
      setFocusing(e.altKey && e.shiftKey);
    };
    const blur = (): void => { focusStart.current = null; setFocusScreen(null); setFocusing(false); };
    window.addEventListener("keydown", key); window.addEventListener("keyup", key); window.addEventListener("blur", blur);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("keyup", key); window.removeEventListener("blur", blur); };
  }, []);
  const queueVideos = useCallback((urls: string[], entry: Project, report = false): void => {
    for (const url of urls) {
      const key = `${entry.drawingId}:${url}`;
      if (queuedVideos.current.has(key)) continue;
      queuedVideos.current.add(key);
      const problemTitle = entry.problems?.find(p => p.id === entry.problemId)?.title || entry.attempt.prompt;
      void fetch('/api/study-videos', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Practice-Pad': '1' },
        body: JSON.stringify({ url, source: 'canvas', problemId: entry.problemId, problemTitle, drawingId: entry.drawingId }) })
        .then(response => {
          if (!response.ok) throw new Error('Video save failed');
          if (report) setMessage('YouTube video saved. Find it in Videos.');
        }).catch(() => {
          queuedVideos.current.delete(key);
          if (report) setMessage('The link is on the canvas. Video Library could not save it yet.');
        });
    }
  }, []);
  const onCanvasChange = useCallback((elements: readonly ExcalidrawElement[], appState: AppState, files: BinaryFiles): void => {
    if (loadingCanvas.current) return;
    const nextView = { scrollX: appState.scrollX, scrollY: appState.scrollY, zoom: appState.zoom.value, width: appState.width, height: appState.height };
    setView(old => same(old, nextView) ? old : nextView);
    const old = current.current;
    if (!isSketchProject(old)) return;
    const scene = sceneFrom(elements, appState);
    const allFiles = { ...old.files, ...files };
    if (same(scene, old.draft.scene) && same(allFiles, old.files)) return;
    const next = { ...old, files: allFiles, draft: { ...old.draft, scene } };
    change(next);
    queueVideos(scene.elements.flatMap(element => [element.link, element.text].flatMap(value => typeof value === 'string' ? findYoutubeVideos(value) : [])), next);
  }, [change, queueVideos]);
  const loadCanvas = useCallback((next: Project): void => {
    setFocuses([]); setFocusScreen(null); setFocusing(false); setLegacySelection(null);
    setCopyableLink('');
    loadingCanvas.current = true; api.current = null; current.current = next; setProject(next); setCanvasKey(value => value + 1);
  }, []);
  const onReady = useCallback((instance: ExcalidrawImperativeAPI): void => {
    api.current = instance;
    requestAnimationFrame(() => { if (api.current !== instance) return; loadingCanvas.current = false; if (instance.getSceneElements().length) instance.scrollToContent(undefined, { fitToViewport: true, maxZoom: 1 }); });
  }, []);
  const selectLegacyCheckpoint = (selection: LegacySelection): void => {
    if (busy || isSketchProject(current.current)) return;
    loadingCanvas.current = true;
    setCopyableLink('');
    setFocuses([]); setFocusScreen(null); setFocusing(false);
    setLegacySelection(selection); setCanvasKey(value => value + 1);
  };
  const newDrawing = useCallback(async (): Promise<boolean> => {
    if (busy || operationPending.current) return false;
    operationPending.current = true;
    setBusy(true); setImportError(""); loadingCanvas.current = true;
    try {
      const saved = await persist(startSketch(current.current));
      loadCanvas(saved); setMessage("New drawing ready.");
      return true;
    } catch { loadingCanvas.current = false; return false; }
    finally { operationPending.current = false; setBusy(false); }
  }, [busy, loadCanvas, persist]);
  const importAttempt = async (file: File): Promise<void> => {
    if (busy || operationPending.current) return;
    operationPending.current = true; setBusy(true); setImportError(""); loadingCanvas.current = true;
    let imported: Project;
    try { imported = parseImport(await file.text(), file.name.replace(/\.(excalidraw|json)$/i, "")); }
    catch (error) { setImportError(`Not imported: ${error instanceof Error ? error.message : String(error)}`); operationPending.current = false; loadingCanvas.current = false; setBusy(false); return; }
    imported = organizeProblems(imported);
    const problemIds = new Map(imported.problems!.map(p => [p.id, crypto.randomUUID()]));
    imported.problems = imported.problems!.map(p => ({ ...p, id: problemIds.get(p.id)! }));
    for (const entry of [imported, ...(imported.past ?? [])]) {
      entry.problemId = problemIds.get(entry.problemId!)!;
      entry.drawingId = crypto.randomUUID();
      entry.attempt.chapters = entry.attempt.chapters.map(c => ({ ...c, id: crypto.randomUUID() }));
      entry.draft.id = entry.draft.index === null ? crypto.randomUUID() : entry.attempt.chapters[entry.draft.index]?.id;
      for (const [key, draft] of Object.entries(entry.drafts ?? {})) draft.id = key === 'next' ? crypto.randomUUID() : entry.attempt.chapters[Number(key)]?.id;
    }
    const old = current.current;
    const next: Project = { ...imported, problems: [...(old.problems ?? []), ...imported.problems], files: { ...old.files, ...imported.files }, past: [...(shelveProject(old) ?? []), ...(imported.past ?? [])] };
    setBusy(true); loadingCanvas.current = true;
    try { const saved = await persist(next); loadCanvas(saved); setMessage(`Imported ${file.name}. Your previous drawings are kept in Past Excalidraws.`); }
    catch { loadingCanvas.current = false; }
    finally { operationPending.current = false; setBusy(false); }
  };
  const exportLibrary = (): void => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(current.current, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = "excalidraw-library.json"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const retrySave = async (): Promise<void> => {
    if (busy) return;
    if (writer.current) await writer.current.catch(() => {});
    await persist(current.current).catch(() => {});
  };
  const copyDrawingLink = async (): Promise<void> => {
    if (busy || operationPending.current) return;
    const target = current.current;
    const page = location.href;
    const linkFor = (saved: Project) => drawingLink(page, saved, saved.drawingId === target.drawingId ? legacySelection : null,
      hosted ? 'contents' : 'editor');
    setCopyableLink('');
    try {
      const save = writer.current ?? (!revision.current || failure.current ? persist(target) : null);
      if (save) operationPending.current = true;
      const link = save ? save.then(linkFor).finally(() => { operationPending.current = false; }) : linkFor(target);
      const [url, copied] = await Promise.all([link, copyLinkText(link)]);
      const notice = copied ? 'Drawing link copied.' : 'Copy this drawing link.';
      setMessage(notice);
      if (copied) api.current?.setToast({ message: notice });
      else setCopyableLink(url);
    } catch {
      const notice = 'Could not prepare a link. Retry after the drawing saves.';
      setMessage(notice);
      api.current?.setToast({ message: notice });
    }
  };
  const capture = async (includeCanvas: boolean) => {
    if (loadingCanvas.current || operationPending.current) throw new Error('Wait for the drawing to finish opening, then send your question.');
    const capturedAPI = api.current;
    if (includeCanvas) {
      if (!api.current || !drawingBox.current) throw new Error("The canvas is not ready.");
      // Freeze the visible pixels and scene together, before waiting for network persistence.
      await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
      if (loadingCanvas.current || operationPending.current || api.current !== capturedAPI) throw new Error('The drawing changed. Send your question again after it opens.');
    }
    const snapshot = viewing.current;
    let image: string | null = null;
    let context;
    if (includeCanvas) {
      const state = api.current!.getAppState();
      const viewport = { scrollX: state.scrollX, scrollY: state.scrollY, zoom: state.zoom.value, width: state.width, height: state.height };
      image = captureViewport(drawingBox.current!, focuses, viewport);
      context = { ...tutorContext(snapshot, visibleRegions(focuses, viewport)), captureMode: focuses.length ? "focus-regions" : "visible-viewport", viewport };
    } else {
      context = { ...tutorConversationContext(snapshot), captureMode: "conversation-only" };
    }
    if (isSketchProject(snapshot)) {
      const saved = await persist(snapshot);
      if (saved.drawingId !== snapshot.drawingId) {
        setMessage('Your drawing was recovered after another window saved. Your question draft is kept; send it again from this drawing.');
        throw new Error('The drawing was recovered into a new conversation. Send your question again.');
      }
    } else { if (writer.current) await writer.current; if (failure.current) throw failure.current; }
    return { id: snapshot.drawingId!, image, context: { ...context, problemId: snapshot.problemId, attemptNumber: snapshot.attemptNumber } };
  };
  useEffect(() => {
    window.sketchbookFlushDraft = async () => { if (writer.current) await writer.current; if (failure.current) throw failure.current; };
    window.practicePadFlushDraft = window.sketchbookFlushDraft;
    return () => { delete window.sketchbookFlushDraft; delete window.practicePadFlushDraft; };
  }, []);
  useEffect(() => {
    window.sketchbookNewDrawing = newDrawing;
    return () => { delete window.sketchbookNewDrawing; };
  }, [newDrawing]);
  const displayed = legacyView(project, legacySelection);
  viewing.current = displayed;
  const { draft, attempt } = displayed;
  const readOnly = !isSketchProject(project);
  const contentsLink = hosted && project.drawingId && revision.current
    ? drawingLink(location.href, project, legacySelection, 'contents') : null;
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (project.drawingId) params.set('drawingId', project.drawingId);
    if (project.problemId) params.set('problemId', project.problemId);
    // Checkpoint deep links apply only while viewing their original archive.
    if (params.get('new') === '1' || project.drawingId !== initial.drawingId) { params.delete('checkpointId'); params.delete('scene'); }
    params.delete('new');
    params.delete('mode');
    history.replaceState(null, '', `${location.pathname}?${params}${location.hash}`);
  }, [project.drawingId, project.problemId]);

  const finishFocus = (event: React.PointerEvent<HTMLDivElement>): void => {
    const start = focusStart.current; if (!start || !api.current) return;
    const bounds = event.currentTarget.getBoundingClientRect(); const end = { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
    const box = { x: Math.min(start.x, end.x), y: Math.min(start.y, end.y), width: Math.abs(end.x - start.x), height: Math.abs(end.y - start.y) };
    const state = api.current.getAppState();
    if (box.width > 8 && box.height > 8) setFocuses(old => [...old, screenToScene(box, { ...view, scrollX: state.scrollX, scrollY: state.scrollY, zoom: state.zoom.value })]);
    focusStart.current = null; setFocusScreen(null); setFocusing(event.altKey && event.shiftKey);
  };
  const activeProblem = project.problems?.find(p => p.id === project.problemId);
  const openFeedback = (tab: "new" | "queue"): void => {
    setFeedbackRequest({ tab, returnFocus: drawingBox.current?.querySelector<HTMLButtonElement>(".main-menu-trigger") });
  };
  const presentButton = <button type="button" className="sketch-present" disabled={busy} title="Present frames as slides · use ← and → to navigate"
    onClick={() => { if (api.current) setPresentation(capturePresentation(api.current)); }}>Present</button>;
  return <div className="practice-app excalidraw-standalone">
    <header className="practice-header excalidraw-header">
      <div className="app-identity"><h1>Excalidraw</h1><input aria-label="Sketch title" maxLength={2000} disabled={busy} readOnly={readOnly} value={attempt.prompt} placeholder="Untitled sketch" onChange={e => change(renameProblem(current.current, e.target.value))} /></div>
      {contentsLink && <a className="drawing-contents-link" href={contentsLink} target="_blank" rel="noreferrer" aria-label="Drawing contents">Contents</a>}
      <button type="button" className="new-drawing-button" disabled={busy} onClick={() => void newDrawing()}>New drawing</button>
    </header>
    <Feedback mode="system-design" menuRequest={feedbackRequest} />
    <input ref={importFile} type="file" accept="application/json,.json,.excalidraw" hidden disabled={busy}
      onChange={event => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void importAttempt(file); }} />
    <main ref={tutorLayout.workspaceRef} className={`workspace${tutorLayout.stacked ? ' workspace-stacked' : ''}`} style={{
      gridTemplateColumns: `${showDetails ? `${problemLayout.width}px ${problemDividerWidth}px ` : ""}minmax(0,1fr)${showTutor && !tutorLayout.stacked ? ` ${tutorDividerWidth}px ${tutorLayout.size}px` : ""}`,
      gridTemplateRows: tutorLayout.stacked ? `minmax(0,1fr) ${tutorDividerWidth}px ${tutorLayout.size}px` : undefined,
    }}>
      {showDetails && <aside id="design-problems-pane" ref={tutorLayout.libraryRef} className="chapter-panel sketch-details" aria-label="Sketch details">
        <div className="pane-heading"><h2>Sketch details</h2><button aria-label="Close sketch details" onClick={() => setShowDetails(false)}>×</button></div>
        <LegacyHistory project={project} selection={legacySelection} disabled={busy} onSelect={selectLegacyCheckpoint} />
        {activeProblem?.intuition && <details className="imported-question"><summary>Saved notes</summary><TutorMarkdown>{activeProblem.intuition}</TutorMarkdown></details>}
        {draft.notes && draft.notes !== activeProblem?.intuition && <TutorMarkdown>{draft.notes}</TutorMarkdown>}
        {activeProblem?.description && <details className="imported-question" open><summary>Question</summary><TutorMarkdown>{activeProblem.description}</TutorMarkdown></details>}
      </aside>}
      {showDetails && <ProblemPaneResizer width={problemLayout.width} bounds={problemLayout.bounds} onResize={problemLayout.resize} />}
      <section ref={drawingBox} className="drawing" aria-label="Design canvas" aria-busy={busy}>
        {readOnly && <div className="canvas-archive-label">Archived sketch · Read only</div>}
        <Excalidraw theme="dark" aiEnabled={false} key={canvasKey} excalidrawAPI={onReady} onChange={onCanvasChange}
          onPaste={data => { const old = current.current; if (isSketchProject(old) && data.text) queueVideos(findYoutubeVideos(data.text), old, true); return true; }} initialData={{ elements: canvasElements(draft.scene), appState: { viewBackgroundColor: draft.scene.backgroundColor }, files: project.files }} viewModeEnabled={busy || readOnly}
          UIOptions={{ canvasActions: { loadScene: !readOnly, clearCanvas: !readOnly, changeViewBackgroundColor: !readOnly } }}>
          <MainMenu>
            {!readOnly && <MainMenu.DefaultItems.LoadScene />}
            <MainMenu.DefaultItems.SaveToActiveFile />
            <MainMenu.DefaultItems.Export />
            {!readOnly && <MainMenu.DefaultItems.ClearCanvas />}
            <MainMenu.Separator />
            <MainMenu.ItemLink href="/?mode=questions&kind=excalidraw" target="_blank" rel="noreferrer">Past Excalidraws</MainMenu.ItemLink>
            <MainMenu.Item disabled={busy} onClick={() => void newDrawing()}>New drawing</MainMenu.Item>
            <MainMenu.Item disabled={busy} onClick={() => void copyDrawingLink()}>Copy drawing link</MainMenu.Item>
            <MainMenu.Item disabled={busy} onClick={() => importFile.current?.click()}>Import sketch or library</MainMenu.Item>
            <MainMenu.Item disabled={busy} onClick={exportLibrary}>Export all drawings</MainMenu.Item>
            <MainMenu.Item onClick={() => setShowTutor(value => !value)}>{showTutor ? "Hide Tutor" : "Show Tutor"}</MainMenu.Item>
            {readOnly && <MainMenu.Item onClick={() => setShowDetails(value => !value)}>{showDetails ? "Hide sketch details" : "Sketch details"}</MainMenu.Item>}
            <MainMenu.Separator />
            <MainMenu.Item onClick={() => openFeedback("new")}>Feedback</MainMenu.Item>
            <MainMenu.Item onClick={() => openFeedback("queue")}>Apply updates</MainMenu.Item>
            <MainMenu.ItemCustom className="sketch-menu-status">{saveStatus}{message && <div>{message}</div>}</MainMenu.ItemCustom>
            {!readOnly && <><MainMenu.Separator /><MainMenu.DefaultItems.ChangeCanvasBackground /></>}
          </MainMenu>
          <Footer>{presentButton}</Footer>
        </Excalidraw>
        <div className="sketch-mobile-actions">
          {presentButton}
          <button type="button" aria-label="Keyboard shortcuts" onClick={() => api.current?.updateScene({ appState: { openDialog: { name: "help" } } })}>?</button>
        </div>
        <div className="focus-overlays">{focuses.map((focus, i) => { const box = sceneToScreen(focus, view); return <div key={i} className="focus-box" style={{ left: box.x, top: box.y, width: box.width, height: box.height }}><span>Focus {i + 1} <button aria-label={`Remove focus ${i + 1}`} onClick={() => setFocuses(old => old.filter((_, n) => n !== i))}>×</button></span></div>; })}
        {focusScreen && <div className="focus-box selecting" style={{ left: focusScreen.x, top: focusScreen.y, width: focusScreen.width, height: focusScreen.height }} />}</div>
        {(focusing || focusStart.current) && <div className="focus-picker" aria-label="Drag tutor focus area" onPointerDown={e => { const box = e.currentTarget.getBoundingClientRect(); focusStart.current = { x: e.clientX - box.left, y: e.clientY - box.top }; e.currentTarget.setPointerCapture(e.pointerId); }} onPointerMove={e => { const start = focusStart.current; if (!start) return; const b = e.currentTarget.getBoundingClientRect(); const x = e.clientX - b.left, y = e.clientY - b.top; setFocusScreen({ x: Math.min(x, start.x), y: Math.min(y, start.y), width: Math.abs(x - start.x), height: Math.abs(y - start.y) }); }} onPointerUp={finishFocus} />}
      </section>
      {showTutor && <TutorPaneResizer size={tutorLayout.size} bounds={tutorLayout.bounds} onResize={tutorLayout.resize} stacked={tutorLayout.stacked} />}
      <TutorPanel readOnly={readOnly} key={project.drawingId ?? "legacy"} hidden={!showTutor} drawingId={project.drawingId} attachmentScope={`${project.drawingId}:${draft.index === null ? draft.id ?? `next-${attempt.chapters.length}` : attempt.chapters[draft.index]?.id ?? draft.index}`} capture={capture} onHide={() => setShowTutor(false)} startFocus={() => setFocusing(true)} clearFocus={() => setFocuses([])} hasFocus={!!focuses.length} contextLabel={`${readOnly ? `Checkpoint ${(draft.index ?? attempt.chapters.length) + 1} · ` : ""}${focuses.length ? `${focuses.length} focus region${focuses.length === 1 ? "" : "s"}` : "Visible canvas"}`} />
    </main>
    {presentation && <FramePresentation snapshot={presentation} onClose={() => setPresentation(null)} />}
    <div className="design-sr-only" role="status">{message}</div>
    {(saveError || importError || copyableLink) && <footer className="workspace-status">
      {copyableLink && <div className="drawing-link-fallback">
        <label htmlFor="drawing-link">Copy this drawing link.</label>
        <input id="drawing-link" aria-label="Drawing link" readOnly value={copyableLink} onFocus={event => event.currentTarget.select()} />
        <button onClick={() => setCopyableLink('')}>Dismiss</button>
      </div>}
      {importError && <span role="alert">{importError} <button onClick={() => setImportError("")}>Dismiss</button></span>}
      {saveError && <span role="alert">{saveError} <button disabled={busy} onClick={() => void retrySave()}>Retry saving</button> <button disabled={busy} onClick={exportLibrary}>Export recovery backup</button></span>}
    </footer>}
  </div>;
}
