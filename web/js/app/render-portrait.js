// Portrait (1080x1920) themes: 沉浸歌词 and 唱机.
// Geometry lives in web/js/lib/portrait-themes.js; export counterpart: studio/portrait.py.

import { ctx, coverFrame } from "./dom.js";
import { state, mediaDuration, isPlaying, videoIsSelected } from "./state.js";
import { sortedLyrics, parseTime, formatTime } from "./project.js";
import { fitText, drawCover } from "./render-common.js";

const P = window.SongcutPortrait;
const hydrogenTheme = window.SongcutHydrogenTheme;
const vinylTheme = window.SongcutVinylTheme;
const SANS = "'Microsoft YaHei','Noto Sans CJK SC',sans-serif";
const W = P.SIZE.width, H = P.SIZE.height;

const backdrop = document.createElement("canvas");
backdrop.width = W / 2;
backdrop.height = H / 2;
const backdropCtx = backdrop.getContext("2d");
let backdropKey = "";

const rgb = hex => hex.slice(1).match(/../g).map(value => parseInt(value, 16));
const mix = (a, b, f) => a.map((v, i) => Math.round(v + (b[i] - v) * f));
const css = (color, alpha = 1) => `rgba(${color.join(",")},${alpha})`;

/** Cover image used for the blurred backdrop (none while the video is the picture source). */
function backdropImage() {
  return !videoIsSelected() && state.coverImage ? state.coverImage : null;
}

function drawImmersiveBackdrop(project) {
  const colors = hydrogenTheme.displayColors({ ...project, hydrogenAppearance: "dark" });
  const image = backdropImage();
  const key = JSON.stringify([colors, image?.src?.length || 0, image?.src?.slice(-64) || ""]);
  if (key !== backdropKey) {
    backdropKey = key;
    const b = backdropCtx, w = backdrop.width, h = backdrop.height;
    const gradient = b.createLinearGradient(0, 0, 0, h);
    gradient.addColorStop(0, colors[0]); gradient.addColorStop(.55, colors[1]); gradient.addColorStop(1, colors[2]);
    b.fillStyle = gradient; b.fillRect(0, 0, w, h);
    if (image) {
      const sw = image.naturalWidth, sh = image.naturalHeight, k = Math.max(w / sw, h / sh);
      b.save(); b.globalAlpha = .45; b.filter = "blur(40px)";   // 80 px at full size
      b.drawImage(image, (w - sw * k) / 2, (h - sh * k) / 2, sw * k, sh * k);
      b.restore();
    }
    b.fillStyle = "rgba(0,0,0,.18)"; b.fillRect(0, 0, w, h);
  }
  ctx.drawImage(backdrop, 0, 0, W, H);
}

function drawRoundedCover(x, y, size, radius) {
  ctx.save();
  ctx.beginPath(); ctx.roundRect(x, y, size, size, radius); ctx.clip();
  ctx.fillStyle = "#172631"; ctx.fillRect(x, y, size, size);
  ctx.translate(x, y); ctx.scale(size / coverFrame.size, size / coverFrame.size);
  drawCover(0, 0, coverFrame.size);
  ctx.restore();
}

function drawPlayPause(x, y, scale, color, playing) {
  ctx.fillStyle = color;
  if (playing) {
    ctx.beginPath(); ctx.roundRect(x - 30 * scale, y - 44 * scale, 22 * scale, 88 * scale, 5 * scale); ctx.fill();
    ctx.beginPath(); ctx.roundRect(x + 8 * scale, y - 44 * scale, 22 * scale, 88 * scale, 5 * scale); ctx.fill();
  } else {
    ctx.beginPath(); ctx.moveTo(x - 34 * scale, y - 46 * scale); ctx.lineTo(x - 34 * scale, y + 46 * scale);
    ctx.lineTo(x + 46 * scale, y); ctx.closePath(); ctx.fill();
  }
}

/** 沉浸歌词: blurred colour backdrop, small cover, big scrolling lyrics with word fill. */
export function drawImmersive() {
  const project = state.project, I = P.IMMERSIVE, L = I.lyrics;
  const now = state.currentTime, total = mediaDuration();
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1; ctx.filter = "none";
  drawImmersiveBackdrop(project);

  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,.35)"; ctx.shadowBlur = 24; ctx.shadowOffsetY = 8;
  ctx.fillStyle = "#172631"; ctx.beginPath(); ctx.roundRect(I.cover.x, I.cover.y, I.cover.size, I.cover.size, I.cover.radius); ctx.fill();
  ctx.restore();
  drawRoundedCover(I.cover.x, I.cover.y, I.cover.size, I.cover.radius);

  ctx.fillStyle = "rgba(255,255,255,.95)"; ctx.font = `700 ${I.title.size}px ${SANS}`;
  ctx.fillText(fitText(project.title || "未命名歌曲", I.title.width), I.title.x, I.title.baseline);
  ctx.fillStyle = "rgba(255,255,255,.6)"; ctx.font = `400 ${I.artist.size}px ${SANS}`;
  ctx.fillText(fitText(project.artist || "未填写主播", I.artist.width), I.artist.x, I.artist.baseline);

  const mainFont = `700 ${L.size}px ${SANS}`, translationFont = `400 ${L.translationSize}px ${SANS}`;
  const measure = font => text => { ctx.font = font; return ctx.measureText(text).width; };
  const lines = sortedLyrics(project);
  ctx.save();
  ctx.beginPath(); ctx.rect(0, L.clipTop, W, L.clipBottom - L.clipTop); ctx.clip();
  if (!lines.length) {
    ctx.fillStyle = "rgba(255,255,255,.5)"; ctx.font = mainFont;
    ctx.fillText("导入歌词后，会在这里逐句显示", L.x, L.focus + L.ascent);
  }
  const blocks = P.immersiveBlocks(lines, parseTime, measure(mainFont), measure(translationFont), hydrogenTheme.wrapText);
  for (const block of P.immersiveLayout(blocks, now, total).blocks) {
    ctx.font = mainFont;
    const fills = block.current ? P.rowFills(block.rows.map(row => ctx.measureText(row).width), block.fill) : [];
    block.rows.forEach((row, r) => {
      const baseline = block.top + L.ascent + r * L.row;
      if (block.current) {
        ctx.globalAlpha = block.alpha; ctx.filter = "none";
        ctx.fillStyle = "rgba(255,255,255,.4)"; ctx.fillText(row, L.x, baseline);
        if (fills[r] > 0) {
          ctx.save(); ctx.beginPath(); ctx.rect(L.x, block.top + r * L.row, fills[r], L.row); ctx.clip();
          ctx.fillStyle = "#ffffff"; ctx.fillText(row, L.x, baseline); ctx.restore();
        }
      } else {
        ctx.globalAlpha = block.alpha; ctx.filter = block.blur ? `blur(${block.blur}px)` : "none";
        ctx.fillStyle = "#ffffff"; ctx.fillText(row, L.x, baseline);
      }
    });
    if (block.translation) {
      ctx.font = translationFont; ctx.fillStyle = "rgba(255,255,255,.7)";
      ctx.filter = block.blur ? `blur(${block.blur}px)` : "none";
      ctx.fillText(block.translation, L.x, block.top + block.rows.length * L.row + 44);
    }
  }
  ctx.restore();
  ctx.globalAlpha = 1; ctx.filter = "none";

  const G = I.progress, progress = Math.min(1, now / Math.max(total, 1));
  ctx.fillStyle = "rgba(255,255,255,.22)"; ctx.beginPath(); ctx.roundRect(G.x, G.y, G.width, G.height, G.height / 2); ctx.fill();
  ctx.fillStyle = "rgba(255,255,255,.72)"; ctx.fillRect(G.x, G.y, G.width * progress, G.height);
  ctx.fillStyle = "rgba(255,255,255,.55)"; ctx.font = `400 ${G.timeSize}px ${SANS}`;
  ctx.fillText(formatTime(now), G.x, G.timeBaseline);
  ctx.textAlign = "right"; ctx.fillText("−" + formatTime(Math.max(0, total - now)), G.x + G.width, G.timeBaseline);
  ctx.textAlign = "left";

  const C = I.controls;
  ctx.fillStyle = "#ffffff";
  for (const [x, dir] of [[C.prev, -1], [C.next, 1]]) {
    for (const shift of [0, 52]) {
      const tip = x + dir * (52 - shift), back = x - dir * shift;
      ctx.beginPath(); ctx.moveTo(back, C.y - 30); ctx.lineTo(back, C.y + 30); ctx.lineTo(tip, C.y); ctx.closePath(); ctx.fill();
    }
  }
  drawPlayPause(C.play, C.y, 1, "#ffffff", isPlaying());
}

/** 唱机: light backdrop with a colour tint, silver turntable, spinning cover, one-line lyric. */
export function drawTurntable() {
  const project = state.project, T = P.TURNTABLE;
  const now = state.currentTime, total = mediaDuration();
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1; ctx.filter = "none";
  const tint = mix(rgb(hydrogenTheme.normalizeSettings(project).hydrogenBackgroundColors[2]), [255, 255, 255], .5);
  const background = ctx.createLinearGradient(0, 0, 0, H);
  background.addColorStop(0, "#f7f7f8"); background.addColorStop(.5, "#f2f1f0"); background.addColorStop(1, css(tint));
  ctx.fillStyle = background; ctx.fillRect(0, 0, W, H);

  const D = T.deck;
  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,.18)"; ctx.shadowBlur = 40; ctx.shadowOffsetY = 18;
  const deck = ctx.createLinearGradient(D.x, D.y, D.x + D.width, D.y + D.height);
  deck.addColorStop(0, "#dcdddf"); deck.addColorStop(1, "#b9bbbe");
  ctx.fillStyle = deck; ctx.beginPath(); ctx.roundRect(D.x, D.y, D.width, D.height, D.radius); ctx.fill();
  ctx.restore();
  ctx.strokeStyle = "rgba(0,0,0,.08)"; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.roundRect(D.x, D.y, D.width, D.height, D.radius); ctx.stroke();

  const Q = T.platter;
  const ring = ctx.createLinearGradient(Q.cx - Q.ring, Q.cy - Q.ring, Q.cx + Q.ring, Q.cy + Q.ring);
  ring.addColorStop(0, "#c6c8cb"); ring.addColorStop(1, "#8f9194");
  ctx.fillStyle = ring; ctx.beginPath(); ctx.arc(Q.cx, Q.cy, Q.ring, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#121214"; ctx.beginPath(); ctx.arc(Q.cx, Q.cy, Q.vinyl, 0, Math.PI * 2); ctx.fill();
  ctx.lineWidth = 1;
  for (let r = 222; r < Q.vinyl - 6; r += 6) {
    ctx.strokeStyle = r % 30 === 0 ? "rgba(255,255,255,.07)" : "rgba(255,255,255,.03)";
    ctx.beginPath(); ctx.arc(Q.cx, Q.cy, r, 0, Math.PI * 2); ctx.stroke();
  }
  ctx.fillStyle = "#1b1b1d"; ctx.beginPath(); ctx.arc(Q.cx, Q.cy, Q.rim, 0, Math.PI * 2); ctx.fill();
  const Lb = T.label;
  ctx.save();
  ctx.beginPath(); ctx.arc(Lb.cx, Lb.cy, Lb.radius, 0, Math.PI * 2); ctx.clip();
  ctx.translate(Lb.cx, Lb.cy); ctx.rotate(vinylTheme.rotationAngle(now, project.vinylSecondsPerTurn)); ctx.translate(-Lb.cx, -Lb.cy);
  ctx.translate(Lb.x, Lb.y); ctx.scale(Lb.size / coverFrame.size, Lb.size / coverFrame.size);
  drawCover(0, 0, coverFrame.size);
  ctx.restore();
  drawTurntableDetails(T);

  ctx.fillStyle = "#141414"; ctx.font = `600 ${T.title.size}px ${SANS}`;
  ctx.fillText(fitText(project.title || "未命名歌曲", T.title.width), T.title.x, T.title.baseline);
  ctx.fillStyle = "#5f5f5f"; ctx.font = `400 ${T.artist.size}px ${SANS}`;
  ctx.fillText(fitText(project.artist || "未填写主播", T.artist.width), T.artist.x, T.artist.baseline);

  const Y = T.lyric, lines = sortedLyrics(project), times = lines.map(line => parseTime(line.time));
  const index = P.activeLine(times, now);
  ctx.font = `400 ${Y.size}px ${SANS}`;
  if (!lines.length) {
    ctx.fillStyle = "#b8b8b8"; ctx.fillText("导入歌词后，会在这里逐句显示", Y.x, Y.baseline);
  } else if (index >= 0) {
    const text = fitText(lines[index].text || "（空白歌词）", Y.width);
    const filled = ctx.measureText(text).width * P.lineFill(times, index, now, total);
    ctx.fillStyle = "#b8b8b8"; ctx.fillText(text, Y.x, Y.baseline);
    if (filled > 0) {
      ctx.save(); ctx.beginPath(); ctx.rect(Y.x, Y.baseline - Y.size * 1.2, filled, Y.size * 1.6); ctx.clip();
      ctx.fillStyle = "#141414"; ctx.fillText(text, Y.x, Y.baseline); ctx.restore();
    }
    if (lines[index].translation) {
      ctx.fillStyle = "#8a8a8a"; ctx.font = `400 ${Y.translationSize}px ${SANS}`;
      ctx.fillText(fitText(lines[index].translation, Y.width), Y.x, Y.translationBaseline);
    }
  }

  const G = T.progress, progress = Math.min(1, now / Math.max(total, 1));
  ctx.fillStyle = "#cfcfcf"; ctx.fillRect(G.x, G.y, G.width, G.height);
  ctx.fillStyle = "#1f1f1f"; ctx.fillRect(G.x, G.y, G.width * progress, G.height);
  ctx.fillStyle = "#111111"; ctx.beginPath(); ctx.arc(G.x + G.width * progress, G.y + G.height / 2, G.knob, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#707070"; ctx.font = `400 ${G.timeSize}px ${SANS}`;
  ctx.fillText(formatTime(now), G.x, G.timeBaseline);
  ctx.textAlign = "right"; ctx.fillText(formatTime(total), G.x + G.width, G.timeBaseline); ctx.textAlign = "left";

  const C = T.controls;
  ctx.fillStyle = "#151515"; ctx.beginPath(); ctx.arc(C.play, C.y, C.playRadius, 0, Math.PI * 2); ctx.fill();
  drawPlayPause(C.play + (isPlaying() ? 0 : 4), C.y, .8, "#ffffff", isPlaying());
  ctx.fillStyle = "#151515";
  ctx.fillRect(C.prev - 34, C.y - 32, 10, 64);
  ctx.beginPath(); ctx.moveTo(C.prev + 30, C.y - 34); ctx.lineTo(C.prev + 30, C.y + 34); ctx.lineTo(C.prev - 22, C.y); ctx.closePath(); ctx.fill();
  ctx.fillRect(C.next + 24, C.y - 32, 10, 64);
  ctx.beginPath(); ctx.moveTo(C.next - 30, C.y - 34); ctx.lineTo(C.next - 30, C.y + 34); ctx.lineTo(C.next + 22, C.y); ctx.closePath(); ctx.fill();
}

/** Tonearm, lever and pitch slider of the turntable (static decoration). */
function drawTurntableDetails(T) {
  const A = T.arm;
  ctx.fillStyle = "#6c6e71"; ctx.beginPath(); ctx.roundRect(A.pivotX - 26, 100, 52, 48, 8); ctx.fill();
  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,.3)"; ctx.shadowBlur = 10; ctx.shadowOffsetY = 6;
  ctx.strokeStyle = "#a9abae"; ctx.lineWidth = 16; ctx.lineCap = "round"; ctx.lineJoin = "round";
  ctx.beginPath(); ctx.moveTo(A.pivotX, A.pivotY); ctx.lineTo(A.pivotX, A.elbowY); ctx.lineTo(A.headX, A.headY); ctx.stroke();
  ctx.restore();
  ctx.save();
  ctx.translate(A.headX, A.headY); ctx.rotate(-Math.PI * 0.18);
  ctx.fillStyle = "#3a3a3c"; ctx.beginPath(); ctx.roundRect(-38, -20, 76, 40, 6); ctx.fill();
  ctx.restore();
  ctx.fillStyle = "#2c2c2e"; ctx.beginPath(); ctx.arc(A.pivotX, A.pivotY, 72, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#9b9da0"; ctx.beginPath(); ctx.arc(A.pivotX, A.pivotY, 46, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#c9cbce"; ctx.beginPath(); ctx.arc(A.pivotX, A.pivotY, 22, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#44b553"; ctx.beginPath(); ctx.arc(152, 830, 18, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#2b2b2b"; ctx.beginPath(); ctx.roundRect(136, 864, 32, 92, 16); ctx.fill();
  ctx.fillStyle = "#2f2f2f"; ctx.beginPath(); ctx.roundRect(872, 860, 48, 120, 10); ctx.fill();
  ctx.fillStyle = "#5a5a5c"; ctx.fillRect(880, 900, 32, 22);
}

/** Where the picture can be dragged / zoomed in the portrait themes. */
export function portraitCoverFrame(theme) {
  if (theme === "immersive-lyrics") {
    const c = P.IMMERSIVE.cover;
    return { x: c.x, y: c.y, size: c.size };
  }
  const l = P.TURNTABLE.label;
  return { cx: l.cx, cy: l.cy, radius: l.radius, size: l.size, x: l.x, y: l.y };
}

