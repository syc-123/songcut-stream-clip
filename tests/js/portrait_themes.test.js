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

const LYRICS_BOX = { x: 66, y: 360, width: 948, height: 1080 };   // default 歌词与翻译 area
const FRAME = P.lyricFrame('immersive-lyrics', LYRICS_BOX, { main: 76, translation: 38 });

function blocks(frame = FRAME) {
  const lines = [0, 2, 4, 6, 8].map(t => ({ time: t, text: `第${t}句`, translation: t === 2 ? 'tr' : '' }));
  const wrap = text => [text];
  return P.immersiveBlocks(lines, Number, () => 100, () => 50, wrap, frame);
}

test('default areas reproduce the original fixed layout', () => {
  assert.deepEqual([FRAME.x, FRAME.width, FRAME.focus, FRAME.row, FRAME.ascent, FRAME.gap, FRAME.fade],
    [86, 908, 560, 96, 80, 64, 160]);
  const progress = P.progressLayout('turntable-player', { x: 71, y: 1580, width: 938, height: 120 }, { current: 34, total: 34 });
  assert.deepEqual([progress.x, progress.width, progress.y, progress.timeBaseline], [83, 914, 1610, 1680]);
  const controls = P.controlsLayout('immersive-lyrics', { x: 220, y: 1680, width: 640, height: 130 });
  assert.deepEqual([controls.prev, controls.play, controls.next, controls.y, controls.scale], [290, 540, 790, 1745, 1]);
  const info = P.infoLayout('turntable-player', { x: 83, y: 1093, width: 914, height: 190 }, { title: 72, artist: 46 });
  assert.deepEqual([info.titleBaseline, info.artistBaseline], [1175, 1262]);
  const lyric = P.lyricFrame('turntable-player', { x: 83, y: 1320, width: 914, height: 150 }, { main: 46, translation: 34 });
  assert.deepEqual([lyric.baseline, lyric.translationBaseline], [1385, 1448]);
});

test('areas, sizes and options change the geometry', () => {
  const big = P.lyricFrame('immersive-lyrics', { ...LYRICS_BOX, width: 600 }, { main: 60, translation: 30 },
    { activeScale: 150, lineSpacing: 200 });
  assert.equal(big.width, 560);
  assert.equal(big.activeSize, 90);
  assert.equal(big.gap, 60 * 64 / 76 * 2);
  const small = P.controlsLayout('turntable-player', { x: 0, y: 0, width: 320, height: 184 });
  assert.equal(small.scale, .5);
  assert.equal(small.playRadius, 46);
  assert.deepEqual(P.footerLayout({ x: 594, y: 1840, width: 400, height: 60 }, 24), { right: 994, baseline: 1874, size: 24, width: 400 });
});

test('immersive layout scrolls the current line to the focus and dims the rest', () => {
  const layout = P.immersiveLayout(blocks(), 2.5, 10, FRAME);
  assert.equal(layout.selected, 1);
  const current = layout.blocks.find(b => b.current);
  assert.equal(current.index, 1);
  assert.equal(Math.round(current.top), FRAME.focus);
  assert.equal(current.active, 1);
  assert.equal(current.blur, 0);
  assert.equal(current.fill, 0.25);
  const past = layout.blocks.find(b => b.index === 0);
  const next = layout.blocks.find(b => b.index === 2);
  assert.equal(past.active, 0);
  assert.equal(past.fill, 1, 'sung lines stay filled');
  assert.ok(past.blur > 0 && next.blur > 0);
  assert.ok(next.dimAlpha > past.dimAlpha, 'coming lines are brighter than sung ones');
});

test('lines cross-fade their brightness and blur over 0.3 s after a new line starts', () => {
  const b = blocks();
  const at = seconds => P.immersiveLayout(b, seconds, 10, FRAME).blocks;
  const old = seconds => at(seconds).find(block => block.index === 0);
  const fresh = seconds => at(seconds).find(block => block.index === 1);
  assert.equal(old(1.99).active, 1);
  assert.ok(old(2.1).active > 0 && old(2.1).active < 1, 'the old line fades out of the current layer');
  assert.ok(fresh(2.1).active > 0 && fresh(2.1).active < 1, 'the new line fades in');
  assert.ok(old(2.1).blur > 0 && old(2.1).blur < 5);
  assert.equal(old(2 + P.CROSSFADE).active, 0);
  assert.equal(old(2 + P.CROSSFADE).blur, 5);
  assert.equal(fresh(2 + P.CROSSFADE).active, 1);
});

test('the dim layer is feathered per pixel at the area edges', () => {
  assert.equal(P.lyricsMask(FRAME, FRAME.clipTop - 1), 0);
  assert.equal(P.lyricsMask(FRAME, FRAME.clipTop + FRAME.fade / 2), 0.5);
  assert.equal(P.lyricsMask(FRAME, (FRAME.clipTop + FRAME.clipBottom) / 2), 1);
  assert.equal(P.lyricsMask(FRAME, FRAME.clipBottom), 0);
});

test('the flowing background is smooth, moves with time and stays inside the colours', () => {
  const colors = [[20, 40, 90], [120, 60, 140], [60, 30, 40]];
  const a = P.fluidColor(colors, 0.5, 0.5, 0), b = P.fluidColor(colors, 0.5, 0.5, 20);
  assert.notDeepEqual(a.map(Math.round), b.map(Math.round), 'it flows');
  const step = P.fluidColor(colors, 0.5, 0.5 + 1 / 1920, 0);
  assert.ok(a.every((value, i) => Math.abs(value - step[i]) < 0.5), 'no visible step between neighbouring rows');
  for (const value of a) assert.ok(value >= 0 && value <= 140 * P.FLUID_SHADE);
  assert.deepEqual(P.dimTint([[0, 0, 0], [100, 0, 200], [0, 0, 0]]), [196, 158, 234]);
});

test('immersive scroll eases over 0.3 s between lines', () => {
  const b = blocks();
  const before = P.immersiveLayout(b, 1.99, 10, FRAME).anchor;
  const middle = P.immersiveLayout(b, 2.1, 10, FRAME).anchor;
  const after = P.immersiveLayout(b, 2.4, 10, FRAME).anchor;
  assert.ok(before < middle && middle < after);
  assert.equal(after, b[1].offset);
});

test('record speed 0 means 不旋转', () => {
  const V = require('../../web/js/lib/vinyl-theme.js');
  assert.equal(V.normalizeSecondsPerTurn(0), 0);
  assert.equal(V.normalizeSecondsPerTurn('0'), 0);
  assert.equal(V.normalizeSecondsPerTurn(null), 40);
  assert.equal(V.normalizeSecondsPerTurn(undefined), 40);
  assert.equal(V.rotationAngle(12.3, 0), 0);
});

test('background blur defaults to 80 px and stays within 0-200', () => {
  assert.equal(P.backdropBlur({}), 80);
  assert.equal(P.backdropBlur({ immersiveBackdropBlur: 0 }), 0);
  assert.equal(P.backdropBlur({ immersiveBackdropBlur: 999 }), 200);
  assert.equal(P.backdropBlur({ immersiveBackdropBlur: 'x' }), 80);
});
