/**
 * Vitest test setup file.
 * This file is run before each test file.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

// ---------------------------------------------------------------------------
// jsdom layout shims for ProseMirror / TipTap.
// jsdom has no layout engine, so when the editor changes selection it calls
// coordsAtPos -> getClientRects()/scrollIntoView on nodes that don't implement
// them and throws. These no-op shims let a real editor run under jsdom (the
// Task 7 ManuscriptEditor tests drive genuine edits). Zero-rects are fine —
// no test asserts on geometry.
// ---------------------------------------------------------------------------
const emptyRect = () => ({
  x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0,
  toJSON() { return {}; },
});
const emptyRectList = () => Object.assign([], { item: () => null }) as unknown as DOMRectList;

for (const proto of [
  typeof Element !== 'undefined' ? Element.prototype : null,
  typeof Range !== 'undefined' ? Range.prototype : null,
]) {
  if (!proto) continue;
  const p = proto as unknown as {
    getClientRects?: () => DOMRectList;
    getBoundingClientRect?: () => DOMRect;
  };
  p.getClientRects = () => emptyRectList();
  p.getBoundingClientRect = () => emptyRect() as DOMRect;
}
if (typeof Element !== 'undefined' && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

// ---------------------------------------------------------------------------
// BlockNote / Mantine shims (GW 3.8). jsdom implements neither ResizeObserver
// nor matchMedia; the BlockNote outline editor (and the Mantine UI it wraps)
// call both on mount and throw without them. No-op implementations are enough —
// no test asserts on observed sizes or media queries.
// ---------------------------------------------------------------------------
if (typeof globalThis.ResizeObserver === 'undefined') {
  class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
}
if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

// Cleanup after each test to prevent memory leaks
afterEach(() => {
  cleanup();
});
