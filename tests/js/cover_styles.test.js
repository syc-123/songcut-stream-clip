const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const C = require('../../web/js/lib/cover-styles.js');

const schema = JSON.parse(fs.readFileSync(path.join(__dirname, '../../web/layout-schema.json'), 'utf8'));
const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '../../web/fonts/fonts.json'), 'utf8'));

test('four cover sizes, each with its own layout pseudo-theme', () => {
  assert.deepEqual(Object.keys(C.ASPECTS), ['16x9', '4x3', '3x4', '9x16']);
  assert.deepEqual([C.ASPECTS['4x3'].width, C.ASPECTS['4x3'].height], [1440, 1080]);
  for (const aspect of Object.keys(C.ASPECTS)) {
    const groups = schema.themes[C.layoutTheme(aspect)];
    assert.deepEqual(Object.keys(groups), ['frame', 'extra', 'title', 'artist']);
    const { width, height } = C.ASPECTS[aspect];
    for (const def of Object.values(groups)) {
      assert.ok(def.x >= 0 && def.y >= 0 && def.x + def.width <= width && def.y + def.height <= height, aspect);
      assert.equal(def.clip, false, 'glow and shadows may leave the area');
    }
    assert.ok(groups.title.texts.title.size > groups.artist.texts.artist.size * 3, 'the title is the main text');
    assert.ok(groups.title.y + groups.title.height < groups.artist.y, 'title sits above the artist line');
  }
  assert.equal(C.layoutTheme('nope'), 'cover-16x9');
});

test('defaults: artist shown as "covered by", not embedded, PNG', () => {
  const cover = C.normalizeCover();
  assert.equal(cover.showArtist, true);
  assert.equal(cover.artistPrefix, 'covered by');
  assert.equal(cover.embed, false);
  assert.equal(cover.format, 'png');
  assert.deepEqual(C.coverTexts(cover, { title: '歌名A', artist: '主播B' }),
    { title: '歌名A', artist: 'covered by 主播B', extra: '' });
  assert.equal(C.coverTexts({ ...cover, showArtist: false }, { artist: 'x' }).artist, '');
  assert.equal(C.coverTexts({ ...cover, title: '第一行\n第二行' }, { title: 'x' }).title, '第一行\n第二行');
});

test('settings are clamped and bad values dropped', () => {
  const cover = C.normalizeCover({ aspect: '1x1', background: { x: 5, zoom: 0 }, dim: 400, format: 'gif',
    imageData: 'javascript:alert(1)', styles: { title: { strokeWidth: 999, fill: 'red', align: 'middle', weight: '300' } } });
  assert.equal(cover.aspect, '16x9');
  assert.deepEqual(cover.background, { x: 1, y: 0, zoom: 1 });
  assert.equal(cover.dim, 90);
  assert.equal(cover.format, 'png');
  assert.equal(cover.imageData, '');
  assert.equal(cover.styles.title.strokeWidth, 40);
  assert.equal(cover.styles.title.fill, '#ffffff');
  assert.equal(cover.styles.title.align, 'center');
  assert.equal(cover.styles.title.weight, 300);
});

test('presets pick a font for the script of the text, and every preset font is bundled', () => {
  assert.equal(C.scriptOf('名前を呼ぶよ'), 'ja');
  assert.equal(C.scriptOf('半句再見'), 'zh');
  assert.equal(C.scriptOf('Ref:rain'), 'latin');
  assert.equal(C.presetFor('brush', 'title', '半句再見').font, 'Zhi Mang Xing');
  assert.equal(C.presetFor('brush', 'title', '名前を呼ぶよ').font, 'Yuji Syuku');
  assert.equal(C.presetFor('neon', 'title', 'FIRE').style.fillOpacity, 0);
  assert.equal(C.presetFor('nope', 'title', 'x'), null);
  const bundled = new Set(manifest.map(item => item.family));
  for (const [id, preset] of Object.entries(C.PRESETS)) {
    for (const part of ['title', 'artist']) {
      for (const family of Object.values(preset[part].fonts)) assert.ok(bundled.has(family), `${id}: ${family}`);
    }
  }
  assert.ok(Object.keys(C.PRESETS).length >= 10);
});

test('background fills the canvas and never shows an edge', () => {
  const centre = C.backgroundPlacement(1000, 1000, 1920, 1080, { x: 0, y: 0, zoom: 1 });
  assert.deepEqual([centre.width, centre.height, centre.x], [1920, 1920, 0]);
  const far = C.backgroundPlacement(1000, 1000, 1920, 1080, { x: 0, y: 1, zoom: 1 });
  assert.equal(far.y, 0, 'clamped to the top edge');
  const zoomed = C.backgroundPlacement(1000, 1000, 1920, 1080, { x: -1, y: 0, zoom: 2 });
  assert.equal(zoomed.x + zoomed.width, 1920, 'clamped to the right edge');
});

test('the title grows upward, the artist line hangs from the top of its area', () => {
  const box = { x: 0, y: 100, width: 500, height: 200 };
  const oneLine = C.firstBaseline(box, 1, 100, 110, 'bottom');
  const twoLines = C.firstBaseline(box, 2, 100, 110, 'bottom');
  assert.equal(oneLine - twoLines, 110);
  assert.equal(C.firstBaseline(box, 3, 100, 110, 'top'), 100 + 86);
});
