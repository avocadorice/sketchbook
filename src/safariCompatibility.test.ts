import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { safariMarkdownSource } from '../build/safariCompatibility';

const dependency = import.meta.resolve('mdast-util-gfm-autolink-literal').replace(/index\.js$/, 'lib/index.js');
const original = readFileSync(new URL(dependency), 'utf8');

test('Safari-compatible GFM matcher preserves email boundaries and text around links', async () => {
  // Import the real transformed dependency, not a duplicate implementation of it.
  // Absolute dependency URLs let this read-only test module run without writing
  // a patched copy into node_modules or the live application build.
  const compatible = safariMarkdownSource(original).replace(/^(import[^\n]+ from )'([^']+)'/gm,
    (_match, statement: string, specifier: string) => `${statement}${JSON.stringify(import.meta.resolve(specifier))}`);
  const patched = await import(`data:text/javascript;base64,${Buffer.from(compatible).toString('base64')}`);
  const native = await import(dependency);
  const sample = (text: string) => ({ type: 'root', children: [{ type: 'paragraph', children: [{ type: 'text', value: text }] }] });
  const texts = [
    'jane@example.com', 'Email jane+work@example.com or bob@sub.example.org.',
    '(jane@example.com), jane@example.com; two@example.org',
    '/jane@example.com', 'a/jane@example.com', 'éjane@example.com', '汉jane@example.com',
    '→jane@example.com', '😀jane@example.com', '—jane@example.com', '\njane@example.com',
    'https://example.com/path/jane@example.com', 'www.example.com jane@example.com',
    'jane@example.123', 'jane@example.c_', 'a@b.com!next@host.org', 'plain text without links',
  ];
  for (const prefix of ['a', '.', '/', '-', '(', ' ', '\t', 'é', '→', '😀', '']) {
    for (const address of ['x@y.com', 'x+y@sub.y.com', 'x_y@y.net', '.x@y.com']) texts.push(prefix + address);
  }
  for (const text of texts) {
    const expected = sample(text), actual = sample(text);
    native.gfmAutolinkLiteralFromMarkdown().transforms[0](expected);
    patched.gfmAutolinkLiteralFromMarkdown().transforms[0](actual);
    assert.deepEqual(actual, expected, `GFM autolinks changed for ${JSON.stringify(text)}`);
  }
  assert.ok(!compatible.includes('(?<='), 'eager dependency must contain no lookbehind assertion');
});

test('dependency changes cannot silently reintroduce the unsupported startup regex', () => {
  assert.throws(() => safariMarkdownSource('export function changedImplementation() {}'), /implementation changed/);
});
