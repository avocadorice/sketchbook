import { createRoot } from "react-dom/client";
import { EditorErrorBoundary, EditorUnavailable } from './EditorErrorBoundary';
import "@excalidraw/excalidraw/index.css";
import "./app.css";

window.EXCALIDRAW_ASSET_PATH = new URL("./excalidraw-assets/", document.baseURI).href;
const root = createRoot(document.getElementById("root")!);
// Keep the plain HTML fallback available even when a dependency fails to parse.
void import('./App').then(({ App }) => {
  root.render(<EditorErrorBoundary><App /></EditorErrorBoundary>);
  window.excalidrawBootComplete?.();
}).catch(error => {
  if (window.excalidrawBootFailed) window.excalidrawBootFailed(error);
  else root.render(<EditorUnavailable error={error} />);
});
