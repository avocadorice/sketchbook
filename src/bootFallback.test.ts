import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

function bootPage() {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const script = html.match(/<script id="excalidraw-boot-script">([\s\S]*?)<\/script>/)?.[1];
  assert.ok(script);
  const nodes = new Map(['heading', 'message', 'details', 'error'].map(name => [`excalidraw-boot-${name}`, { textContent: '', hidden: name === 'details' }]));
  const events: Record<string, (event: Record<string, unknown>) => void> = {};
  let watchdog = () => {};
  let cleared = false;
  const browser = {
    setTimeout(callback: () => void) { watchdog = callback; return 1; },
    clearTimeout() { cleared = true; },
    addEventListener(name: string, handler: (event: Record<string, unknown>) => void) { events[name] = handler; },
    excalidrawBootFailed: undefined as undefined | ((error: unknown) => void),
    excalidrawBootComplete: undefined as undefined | (() => void),
  };
  runInNewContext(script, { window: browser, document: { getElementById: (id: string) => nodes.get(id) } });
  return { html, nodes, events, browser, watchdog: () => watchdog(), wasCleared: () => cleared };
}

test('plain HTML reports module load and syntax failures before React can mount', () => {
  const page = bootPage();
  assert.match(page.html, /<noscript>/);
  assert.match(page.html, />Reload page<\/a>/);
  page.events.error({ message: 'SyntaxError: Invalid regular expression' });
  assert.equal(page.nodes.get('excalidraw-boot-heading')?.textContent, 'Excalidraw could not start');
  assert.equal(page.nodes.get('excalidraw-boot-error')?.textContent, 'SyntaxError: Invalid regular expression');
  assert.equal(page.nodes.get('excalidraw-boot-details')?.hidden, false);
  assert.equal(page.wasCleared(), true);
});

test('the boot watchdog provides a recovery screen and never replaces a mounted editor', () => {
  const page = bootPage();
  page.watchdog();
  assert.equal(page.nodes.get('excalidraw-boot-heading')?.textContent, 'The editor is taking longer than expected');
  assert.match(page.nodes.get('excalidraw-boot-message')?.textContent || '', /saved sketches remain/);
  page.events.unhandledrejection({ reason: { message: 'Module fetch failed' } });
  assert.equal(page.nodes.get('excalidraw-boot-error')?.textContent, 'Module fetch failed');
  page.browser.excalidrawBootComplete?.();
  assert.equal(page.wasCleared(), true);
  page.nodes.clear();
  assert.doesNotThrow(() => page.events.error({ message: 'Unrelated later error' }));
});
