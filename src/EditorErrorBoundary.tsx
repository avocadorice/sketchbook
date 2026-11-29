import { Component, type ReactNode } from 'react';

export function EditorUnavailable({ error }: { error: unknown }): React.JSX.Element {
  const message = error instanceof Error ? error.message : String(error || 'The drawing view could not open.');
  return <main className="excalidraw-boot" role="alert">
    <h1>Excalidraw could not open the drawing view</h1>
    <p>Your saved sketches remain on the host Mac. Reload the page to reopen the editor.</p>
    <details><summary>Error details</summary><pre>{message.slice(0, 800)}</pre></details>
    <button onClick={() => location.reload()}>Reload page</button>
  </main>;
}

export class EditorErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean; error: unknown }> {
  state = { failed: false, error: null as unknown };
  static getDerivedStateFromError(error: unknown) { return { failed: true, error }; }
  render(): ReactNode {
    return this.state.failed ? <EditorUnavailable error={this.state.error} /> : this.props.children;
  }
}
