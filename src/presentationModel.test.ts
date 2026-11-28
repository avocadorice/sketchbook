import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { ExcalidrawElement, ExcalidrawFrameElement } from '@excalidraw/excalidraw/element/types';
import { initialPresentationSlide, presentationFrames, presentationKey, presentationSlide, presentationSwipe } from './presentationModel';

const frame = (id: string, x: number, y: number, fields: Partial<ExcalidrawFrameElement> = {}): ExcalidrawFrameElement =>
  ({ id, type: 'frame', x, y, width: 1600, height: 900, isDeleted: false, ...fields } as ExcalidrawFrameElement);

test('frames follow canvas order and ignore deleted, collapsed and invalid frames', () => {
  const elements = [frame('bottom', 0, 1200), frame('right', 1800, 0), frame('left', 0, 0),
    frame('deleted', 0, -100, { isDeleted: true }), frame('collapsed', 0, -200, { width: 0 }),
    frame('invalid', 0, NaN), { ...frame('shape', 0, -300), type: 'rectangle' } as ExcalidrawElement];
  const before = structuredClone(elements);
  assert.deepEqual(presentationFrames(elements).map(item => item.id), ['left', 'right', 'bottom']);
  assert.deepEqual(elements, before, 'sorting must never reorder the editable scene');
});

test('presentation starts at a selected frame or its selected child and otherwise starts first', () => {
  const frames = [frame('first', 0, 0), frame('second', 0, 1000)];
  const child = { ...frame('text', 0, 1050), type: 'text', frameId: 'second' } as unknown as ExcalidrawElement;
  const elements = [...frames, child];
  assert.equal(initialPresentationSlide(frames, elements, { second: true }), 1);
  assert.equal(initialPresentationSlide(frames, elements, { text: true }), 1);
  assert.equal(initialPresentationSlide(frames, elements, { missing: true }), 0);
  assert.equal(initialPresentationSlide([], [], {}), 0);
});

test('navigation stops at deck boundaries and accepts normal presentation keys', () => {
  assert.equal(presentationSlide(0, 'previous', 3), 0);
  assert.equal(presentationSlide(2, 'next', 3), 2);
  assert.equal(presentationSlide(0, 'next', 3), 1);
  assert.equal(presentationSlide(1, 'previous', 3), 0);
  assert.equal(presentationSlide(1, 'last', 3), 2);
  assert.equal(presentationSlide(2, 'first', 3), 0);
  assert.equal(presentationSlide(0, 'next', 0), 0);
  assert.equal(presentationKey('ArrowRight'), 'next');
  assert.equal(presentationKey('PageUp'), 'previous');
  assert.equal(presentationKey(' '), 'next');
  assert.equal(presentationKey('Escape'), 'close');
  assert.equal(presentationKey('Delete'), undefined);
});

test('touch navigation requires an intentional horizontal swipe', () => {
  assert.equal(presentationSwipe({ x: 100, y: 100 }, { x: 20, y: 110 }), 'next');
  assert.equal(presentationSwipe({ x: 20, y: 100 }, { x: 100, y: 110 }), 'previous');
  assert.equal(presentationSwipe({ x: 100, y: 100 }, { x: 90, y: 100 }), undefined);
  assert.equal(presentationSwipe({ x: 100, y: 100 }, { x: 40, y: 180 }), undefined);
});
