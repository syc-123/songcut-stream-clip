const test = require('node:test');
const assert = require('node:assert/strict');
const P = require('../../web/js/lib/portrait-themes.js');

test('portrait themes use a 1080x1920 canvas, the others stay 16:9', () => {
  assert.deepEqual(P.canvasSize('immersive-lyrics'), { width: 1080, height: 1920 });
  assert.deepEqual(P.canvasSize('turntable-player'), { width: 1080, height: 1920 });
  assert.deepEqual(P.canvasSize('flow-player'), { width: 1920, height: 1080 });
  assert.equal(P.isPortrait('vinyl-player'), false);
});

test('word fill runs evenly from a line start to the next line', () => {
  const times = [1, 3, 4];
  assert.equal(P.lineFill(times, 0, 0.5, 6), 0);
  assert.equal(P.lineFill(times, 0, 2, 6), 0.5);
  assert.equal(P.lineFill(times, 0, 3.5, 6), 1);
  assert.equal(P.lineFill(times, 2, 5, 6), 0.5, 'the last line fills until the song end');
  assert.equal(P.lineFill(times, 5, 5, 6), 0);
});

test('active line tolerates small timing jitter', () => {
  assert.equal(P.activeLine([1, 2], 0.5), -1);
  assert.equal(P.activeLine([1, 2], 1.99), 1);
  assert.equal(P.activeLine([1, 2], 5), 1);
});

test('fill is spread over wrapped rows in order', () => {
  assert.deepEqual(P.rowFills([100, 50], 0.5), [75, 0]);
  assert.deepEqual(P.rowFills([100, 50], 1), [100, 50]);
  assert.deepEqual(P.rowFills([100, 50], 0), [0, 0]);
});

function blocks() {
  const lines = [0, 2, 4, 6, 8].map(t => ({ time: t, text: `第${t}句`, translation: t === 2 ? 'tr' : '' }));
  const wrap = text => [text];
  return P.immersiveBlocks(lines, Number, () => 100, () => 50, wrap);
}

test('immersive layout scrolls the current line to the focus and dims the rest', () => {
  const layout = P.immersiveLayout(blocks(), 2.5, 10);
  assert.equal(layout.selected, 1);
  const current = layout.blocks.find(b => b.current);
  assert.equal(current.index, 1);
  assert.equal(Math.round(current.top), P.IMMERSIVE.lyrics.focus);
  assert.equal(current.blur, 0);
  assert.equal(current.fill, 0.25);
  const past = layout.blocks.find(b => b.index === 0);
  const next = layout.blocks.find(b => b.index === 2);
  assert.ok(past.alpha < current.alpha && next.alpha < current.alpha);
  assert.ok(past.blur > 0 && next.blur > 0);
});

test('immersive scroll eases over 0.3 s between lines', () => {
  const b = blocks();
  const before = P.immersiveLayout(b, 1.99, 10).anchor;
  const middle = P.immersiveLayout(b, 2.1, 10).anchor;
  const after = P.immersiveLayout(b, 2.4, 10).anchor;
  assert.ok(before < middle && middle < after);
  assert.equal(after, b[1].offset);
});
