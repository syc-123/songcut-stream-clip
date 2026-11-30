// Geometry and lyric motion of the portrait (1080x1920) themes 沉浸歌词 and 唱机.
// Pure functions shared by the preview; studio/portrait.py mirrors them for export.
(function (root) {
  "use strict";
  const SIZE = Object.freeze({ width: 1080, height: 1920 });
  const PORTRAIT_THEMES = ["immersive-lyrics", "turntable-player"];

  const IMMERSIVE = Object.freeze({
    cover: { x: 86, y: 120, size: 190, radius: 14 },
    title: { x: 316, baseline: 196, size: 46, width: 678 },
    artist: { x: 316, baseline: 256, size: 40, width: 678 },
    lyrics: { x: 86, width: 908, clipTop: 360, clipBottom: 1440, focus: 560, size: 76, row: 96,
      ascent: 80, maxRows: 3, translationSize: 38, translationRow: 54, gap: 64, fade: 120 },
    progress: { x: 86, y: 1540, width: 908, height: 10, timeBaseline: 1606, timeSize: 34 },
    controls: { y: 1745, prev: 290, play: 540, next: 790 }
  });

  const TURNTABLE = Object.freeze({
    deck: { x: 83, y: 130, width: 914, height: 880, radius: 46 },
    platter: { cx: 540, cy: 567, ring: 384, vinyl: 356, rim: 212 },
    label: { cx: 540, cy: 567, radius: 200, x: 340, y: 367, size: 400 },
    arm: { pivotX: 884, pivotY: 282, elbowY: 770, headX: 800, headY: 900 },
    title: { x: 83, baseline: 1175, size: 72, width: 914 },
    artist: { x: 83, baseline: 1262, size: 46, width: 914 },
    lyric: { x: 83, baseline: 1385, size: 46, width: 914, translationBaseline: 1448, translationSize: 34 },
    progress: { x: 83, y: 1610, width: 914, height: 4, knob: 12, timeBaseline: 1680, timeSize: 34 },
    controls: { y: 1790, prev: 318, play: 540, next: 762, playRadius: 92 }
  });

  const ease = value => 1 - Math.pow(1 - Math.max(0, Math.min(1, value)), 3);

  function isPortrait(theme) { return PORTRAIT_THEMES.includes(theme); }
  function canvasSize(theme) { return isPortrait(theme) ? SIZE : { width: 1920, height: 1080 }; }

  /** Fraction of a line already sung: linear from its start to the next line (or the song end). */
  function lineFill(times, index, seconds, duration) {
    if (index < 0 || index >= times.length) return 0;
    const start = times[index];
    const end = index + 1 < times.length ? times[index + 1] : duration;
    if (!(end > start)) return seconds >= start ? 1 : 0;
    return Math.max(0, Math.min(1, (seconds - start) / (end - start)));
  }

  /** Index of the line being sung (-1 before the first). */
  function activeLine(times, seconds) {
    let index = -1;
    for (let i = 0; i < times.length; i++) { if (times[i] <= seconds + 0.02) index = i; else break; }
    return index;
  }

  /** 沉浸歌词: wrap every line into rows and stack the blocks.
   *  measureMain / measureTranslation return text widths in px. */
  function immersiveBlocks(lines, parseTime, measureMain, measureTranslation, wrapText) {
    const L = IMMERSIVE.lyrics;
    let offset = 0;
    return lines.map((line, index) => {
      const rows = wrapText(line.text || "（空白歌词）", measureMain, L.width, L.maxRows);
      const translation = line.translation ? wrapText(line.translation, measureTranslation, L.width, 1)[0] : "";
      const height = rows.length * L.row + (translation ? L.translationRow : 0);
      const block = { index, time: parseTime(line.time), rows, translation, height, offset };
      offset += height + L.gap;
      return block;
    });
  }

  /** Where each block is at `seconds`: eased 0.3 s scroll towards the current line. */
  function immersiveLayout(blocks, seconds, duration) {
    const L = IMMERSIVE.lyrics;
    let selected = -1, start = 0, origin = 0, target = 0;
    for (const block of blocks) {
      if (block.time > seconds + 0.02) break;
      origin += (target - origin) * ease((block.time - start) / 0.3);
      target = block.offset; start = block.time; selected = block.index;
    }
    const anchor = origin + (target - origin) * ease((seconds - start) / 0.3);
    const times = blocks.map(block => block.time);
    const visible = [];
    for (const block of blocks) {
      const top = L.focus + block.offset - anchor;
      if (top + block.height <= L.clipTop || top >= L.clipBottom) continue;
      const center = top + block.height / 2;
      const edge = Math.max(0, Math.min(1, (center - L.clipTop) / L.fade, (L.clipBottom - center) / L.fade));
      const distance = block.index - selected;
      const current = distance === 0;
      const alpha = edge * (current ? 1 : distance < 0 ? 0.22 : Math.max(0.2, 0.42 - 0.05 * (distance - 1)));
      const blur = current ? 0 : distance < 0 ? 5 : Math.min(10, 2 + 2.5 * (distance - 1));
      visible.push({ ...block, top, alpha, blur, current,
        fill: current ? lineFill(times, block.index, seconds, duration) : 0 });
    }
    return { selected, anchor, blocks: visible };
  }

  /** Split a fill fraction over wrapped rows: px filled in each row. */
  function rowFills(widths, fill) {
    const total = widths.reduce((sum, width) => sum + width, 0);
    let remaining = total * fill;
    return widths.map(width => { const filled = Math.max(0, Math.min(width, remaining)); remaining -= width; return filled; });
  }

  const api = { SIZE, PORTRAIT_THEMES, IMMERSIVE, TURNTABLE, isPortrait, canvasSize, lineFill, activeLine,
    immersiveBlocks, immersiveLayout, rowFills, ease };
  root.SongcutPortrait = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
