// Geometry and lyric motion of the portrait (1080x1920) themes 沉浸歌词 and 唱机.
// Pure functions shared by the preview; studio/portrait.py mirrors them for export.
//
// Every element lives in a free-layout area (web/layout-schema.json). The functions
// below turn an area {x, y, width, height} plus its text sizes / options into the
// positions the drawing code uses. With the default areas they give the original
// fixed layout.
(function (root) {
  "use strict";
  const SIZE = Object.freeze({ width: 1080, height: 1920 });
  const PORTRAIT_THEMES = ["immersive-lyrics", "turntable-player"];

  // Fixed artwork of 唱机 (the deck, record and arm move / scale as whole elements).
  const TURNTABLE = Object.freeze({
    deck: { x: 83, y: 130, width: 914, height: 880, radius: 46 },
    platter: { cx: 540, cy: 567, ring: 384, vinyl: 356, rim: 212 },
    label: { cx: 540, cy: 567, radius: 200, x: 340, y: 367, size: 400 },
    arm: { pivotX: 884, pivotY: 282, elbowY: 770, headX: 800, headY: 900 }
  });
  const COVER_RADIUS = 14;   // 沉浸歌词 cover corners
  const MAX_ROWS = 3;        // 沉浸歌词: a long line wraps into at most 3 rows

  const ease = value => 1 - Math.pow(1 - Math.max(0, Math.min(1, value)), 3);

  function isPortrait(theme) { return PORTRAIT_THEMES.includes(theme); }
  function canvasSize(theme) { return isPortrait(theme) ? SIZE : { width: 1920, height: 1080 }; }

  /** 歌曲信息: title and artist baselines. */
  function infoLayout(theme, box, sizes) {
    const gap = theme === "turntable-player" ? 41 : 20;
    const titleBaseline = box.y + 10 + sizes.title;
    return { x: box.x, width: box.width, titleBaseline, artistBaseline: titleBaseline + gap + sizes.artist,
      titleSize: sizes.title, artistSize: sizes.artist };
  }

  /** 歌词与翻译. 沉浸歌词: scrolling blocks; 唱机: one line and its translation. */
  function lyricFrame(theme, box, sizes, options = {}) {
    const main = sizes.main, translation = sizes.translation;
    if (theme === "turntable-player") {
      const baseline = box.y + 19 + main;
      return { x: box.x, width: box.width, baseline, size: main,
        translationBaseline: baseline + main * 29 / 46 + translation, translationSize: translation };
    }
    // The current line is enlarged by activeScale; every block keeps the enlarged row
    // pitch so the list does not jump when the current line changes.
    const zoom = (options.activeScale ?? 100) / 100, spacing = (options.lineSpacing ?? 100) / 100;
    const active = main * zoom;
    return { x: box.x + 20, width: Math.max(0, box.width - 40), clipTop: box.y, clipBottom: box.y + box.height,
      focus: box.y + box.height * 200 / 1080, size: main, activeSize: active,
      row: active * 96 / 76, ascent: active * 80 / 76, maxRows: MAX_ROWS,
      translationSize: translation, translationRow: translation * 54 / 38, translationOffset: translation * 44 / 38,
      gap: main * 64 / 76 * spacing, fade: Math.min(120, box.height / 4) };
  }

  /** 进度与时间: bar and time baselines. */
  function progressLayout(theme, box, sizes) {
    if (theme === "turntable-player") {
      const y = box.y + 30;
      return { x: box.x + 12, width: Math.max(0, box.width - 24), y, height: 4, knob: 12,
        timeBaseline: y + 4 + 32 + Math.max(sizes.current, sizes.total), currentSize: sizes.current, endSize: sizes.total };
    }
    const y = box.y + 40;
    return { x: box.x, width: box.width, y, height: 10, knob: 0,
      timeBaseline: y + 10 + 22 + Math.max(sizes.current, sizes.remaining), currentSize: sizes.current,
      endSize: sizes.remaining };
  }

  /** 播放按钮: spacing follows the width, icon size fits the area. */
  function controlsLayout(theme, box) {
    const turntable = theme === "turntable-player";
    const scale = Math.min(box.width / 640, box.height / (turntable ? 184 : 130));
    const play = box.x + box.width / 2, spread = (turntable ? 222 : 250) * box.width / 640;
    return { y: box.y + box.height / 2, prev: play - spread, play, next: play + spread, scale,
      playRadius: 92 * scale };
  }

  /** 页脚文字: right-aligned in its area. */
  function footerLayout(box, size) {
    return { right: box.x + box.width, baseline: box.y + 10 + size, size, width: box.width };
  }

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

  /** 沉浸歌词: wrap every line into rows (measured at the current-line size) and stack the blocks.
   *  measureMain / measureTranslation return text widths in px. */
  function immersiveBlocks(lines, parseTime, measureMain, measureTranslation, wrapText, frame) {
    let offset = 0;
    return lines.map((line, index) => {
      const rows = wrapText(line.text || "（空白歌词）", measureMain, frame.width, frame.maxRows);
      const translation = line.translation ? wrapText(line.translation, measureTranslation, frame.width, 1)[0] : "";
      const height = rows.length * frame.row + (translation ? frame.translationRow : 0);
      const block = { index, time: parseTime(line.time), rows, translation, height, offset };
      offset += height + frame.gap;
      return block;
    });
  }

  /** Where each block is at `seconds`: eased 0.3 s scroll towards the current line. */
  function immersiveLayout(blocks, seconds, duration, frame) {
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
      const top = frame.focus + block.offset - anchor;
      if (top + block.height <= frame.clipTop || top >= frame.clipBottom) continue;
      const center = top + block.height / 2;
      const edge = Math.max(0, Math.min(1, (center - frame.clipTop) / frame.fade, (frame.clipBottom - center) / frame.fade));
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

  const api = { SIZE, PORTRAIT_THEMES, TURNTABLE, COVER_RADIUS, isPortrait, canvasSize, infoLayout, lyricFrame,
    progressLayout, controlsLayout, footerLayout, lineFill, activeLine, immersiveBlocks, immersiveLayout, rowFills, ease };
  root.SongcutPortrait = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
