// 流光播放器 preview. Export counterpart: studio/layers.py (_paint_flow_*) + studio/ass.py.

import { canvas, ctx, video, coverFrame } from "./dom.js";
import { state, mediaDuration, isPlaying, videoIsSelected } from "./state.js";
import { sortedLyrics, activeIndex, scrollCenterIndex, formatTime } from "./project.js";
import { themeColors, timeFont, fitText, drawCover, drawFill } from "./render-common.js";
import { flowBackground, flowContrast } from "./backgrounds.js";

const layout = window.SongcutLayout;
const hydrogenTheme = window.SongcutHydrogenTheme;
const flowTextCache = window.SongcutFlowTextCache.createFlowTextCache(() => document.createElement("canvas"));
const ART = { x: 94, y: 126, size: 560 };

// Blurred copy of the cover / video used as the ambient backdrop.
const backdropCanvas = document.createElement("canvas");
backdropCanvas.width = 480;
backdropCanvas.height = 270;
const backdropCtx = backdropCanvas.getContext("2d");
let cachedBackdropImage = null;

function drawBackdrop() {
  const project = state.project;
  const background = flowBackground.frame();
  if (background) {
    drawFill(background, canvas.width, canvas.height, project.flowBackgroundBlur);
    return;
  }
  const source = videoIsSelected() && video.readyState >= 2 ? video : (!videoIsSelected() && state.coverImage ? state.coverImage : null);
  const sw = source && (source.videoWidth || source.naturalWidth);
  const sh = source && (source.videoHeight || source.naturalHeight);
  if (sw && sh) {
    const scale = Math.max(backdropCanvas.width / sw, backdropCanvas.height / sh);
    const cw = backdropCanvas.width / scale;
    const ch = backdropCanvas.height / scale;
    if (source !== state.coverImage || cachedBackdropImage !== source) {
      backdropCtx.fillStyle = "#172631";
      backdropCtx.fillRect(0, 0, backdropCanvas.width, backdropCanvas.height);
      backdropCtx.save();
      backdropCtx.filter = "blur(10px) saturate(.75)";
      backdropCtx.drawImage(source, (sw - cw) / 2, (sh - ch) / 2, cw, ch, 0, 0, backdropCanvas.width, backdropCanvas.height);
      backdropCtx.restore();
      cachedBackdropImage = source === state.coverImage ? source : null;
    }
    ctx.drawImage(backdropCanvas, 0, 0, canvas.width, canvas.height);
  } else {
    ctx.fillStyle = "#172631";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  // Colour wash sampled from the cover / video (shared with the hydrogen theme).
  const colors = hydrogenTheme.normalizeSettings(project).hydrogenBackgroundColors;
  const wash = ctx.createLinearGradient(0, 0, canvas.width, canvas.height);
  colors.forEach((color, index) => {
    const rgb = color.slice(1).match(/../g).map(value => parseInt(value, 16));
    wash.addColorStop([0, .56, 1][index], "rgba(" + rgb.join(",") + ",.8)");
  });
  ctx.fillStyle = wash;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
}

export function drawFlow() {
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1; ctx.filter = "none";
  const project = state.project;
  const W = canvas.width;
  const H = canvas.height;
  const palette = themeColors();
  const now = state.currentTime;
  const total = mediaDuration();
  const progress = Math.min(1, now / Math.max(total, 1));
  drawBackdrop();
  const contrast = flowContrast("lyrics");
  const infoContrast = flowContrast("info"), progressContrast = flowContrast("progress");
  const controlContrast = flowContrast("controls"), footerContrast = flowContrast("footer");
  ctx.fillStyle = "rgba(255,255,255,.025)";
  ctx.fillRect(0, 0, W, H);

  layout.drawGroup(ctx, project, "cover", () => {
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(ART.x, ART.y, ART.size, ART.size, 12);
    ctx.clip();
    ctx.fillStyle = "#172631";
    ctx.fillRect(ART.x, ART.y, ART.size, ART.size);
    ctx.translate(ART.x, ART.y);
    ctx.scale(ART.size / coverFrame.size, ART.size / coverFrame.size);
    drawCover(0, 0, coverFrame.size);
    ctx.restore();
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,.32)";
    ctx.shadowBlur = 34;
    ctx.shadowOffsetY = 18;
    ctx.strokeStyle = "rgba(255,255,255,.28)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(ART.x, ART.y, ART.size, ART.size, 12);
    ctx.stroke();
    ctx.restore();
  });

  layout.drawGroup(ctx, project, "info", () => {
    ctx.textAlign = "left";
    ctx.fillStyle = infoContrast ? infoContrast.color([255, 255, 255], [21, 28, 36], .95) : "rgba(255,255,255,.82)";
    ctx.font = "600 22px 'Microsoft YaHei',sans-serif";
    ctx.fillText(fitText(project.title || "未命名歌曲", 560), 96, 730);
    ctx.fillStyle = infoContrast ? infoContrast.color([255, 255, 255], [21, 28, 36], .85) : "rgba(255,255,255,.66)";
    ctx.font = "18px 'Microsoft YaHei',sans-serif";
    ctx.fillText(fitText(project.artist || "未填写主播", 360), 96, 762);
    ctx.textAlign = "right";
    ctx.fillStyle = infoContrast ? infoContrast.color([255, 255, 255], [21, 28, 36], .95) : "rgba(255,255,255,.80)";
    ctx.font = "700 17px 'Microsoft YaHei',sans-serif";
    ctx.fillText(fitText(project.album || "歌回切片 / SIDE A", 260), 654, 762);
    ctx.textAlign = "left";
  });

  layout.drawGroup(ctx, project, "lyrics", () => {
    const lines = sortedLyrics(project);
    const scrolling = project.lyricDisplay === "scroll";
    const selected = activeIndex(lines, now);
    const center = scrolling && lines.length ? scrollCenterIndex(lines, now) : selected;
    const activeProgress = scrolling && selected > 0 ? Math.max(0, Math.min(1, center - selected + 1)) : 1;
    const base = scrolling ? Math.floor(center) : selected;
    const frac = scrolling ? center - base : 0;
    ctx.save();
    ctx.beginPath();
    ctx.rect(735, 0, W - 735, H);
    ctx.clip();
    if (!lines.length) {
      ctx.fillStyle = contrast ? contrast.active : palette.empty;
      ctx.font = "34px 'Microsoft YaHei',sans-serif";
      ctx.fillText("导入歌词后，会在这里逐句浮现", 810, 520);
    } else {
      for (let offset = -3; offset <= 3; offset++) {
        const index = base + offset;
        if (index < 0 || index >= lines.length) continue;
        const line = lines[index];
        const y = 520 + (offset - frac) * 148;
        const distance = Math.abs(offset - frac);
        const blur = Math.min(5, distance * 1.35);
        const active = index === selected;
        ctx.globalAlpha = active ? activeProgress : Math.max(.13, 1 - distance * .25);
        ctx.filter = "none";
        ctx.fillStyle = contrast ? (active ? contrast.active : contrast.idle) : (active ? palette.activeText : palette.idleText);
        ctx.font = `${active ? "700 " : "600 "}${active ? 39 : 33}px 'Microsoft YaHei','Noto Sans CJK SC',sans-serif`;
        const lyricText = fitText(line.text || "（空白歌词）", 950);
        if (active) ctx.fillText(lyricText, 810, y);
        else flowTextCache.draw(ctx, lyricText, 810, y, blur);
        if (line.translation) {
          ctx.fillStyle = contrast ? (active ? contrast.activeTranslation : contrast.idleTranslation) : (active ? palette.activeTranslation : palette.idleTranslation);
          ctx.font = `${active ? 21 : 18}px 'Microsoft YaHei','Noto Sans CJK SC',sans-serif`;
          const translationText = fitText(line.translation, 950);
          if (active) ctx.fillText(translationText, 812, y + 38);
          else flowTextCache.draw(ctx, translationText, 812, y + 38, blur);
        }
      }
    }
    ctx.restore();
    ctx.globalAlpha = 1;
    ctx.filter = "none";
  });

  layout.drawGroup(ctx, project, "progress", () => {
    const tone = (light, alpha) => progressContrast ? progressContrast.color(light, [21, 28, 36], alpha) : `rgba(${light.join(",")},${alpha})`;
    ctx.fillStyle = progressContrast ? progressContrast.color([255, 248, 245], [21, 28, 36], .95) : palette.muted;
    ctx.font = timeFont(18);
    ctx.fillText(formatTime(now), 96, 810);
    ctx.textAlign = "right";
    ctx.fillText("−" + formatTime(Math.max(0, total - now)), 654, 810);
    ctx.textAlign = "left";
    ctx.fillStyle = tone([255, 255, 255], .38);
    ctx.fillRect(96, 820, 558, 3);
    ctx.fillStyle = tone([255, 255, 255], .96);
    ctx.fillRect(96, 820, 558 * progress, 3);
    ctx.fillStyle = tone([255, 255, 255], .5);
    ctx.fillRect(96, 950, 558, 4);
    ctx.fillStyle = tone([255, 255, 255], .93);
    ctx.fillRect(96, 950, 558 * progress, 4);
    ctx.beginPath();
    ctx.arc(96 + 558 * progress, 952, 8, 0, Math.PI * 2);
    ctx.fill();
  });

  layout.drawGroup(ctx, project, "controls", () => {
    ctx.fillStyle = controlContrast ? controlContrast.color([255, 255, 255], [21, 28, 36], .85) : "rgba(255,255,255,.52)";
    ctx.fillRect(176, 850, 4, 22);
    ctx.beginPath(); ctx.moveTo(214, 849); ctx.lineTo(192, 860); ctx.lineTo(214, 871); ctx.closePath(); ctx.fill();
    ctx.fillStyle = controlContrast ? controlContrast.color([255, 248, 244], [21, 28, 36], 1) : "#fff8f4";
    ctx.beginPath();
    ctx.arc(360, 860, 29, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = controlContrast ? controlContrast.color([64, 53, 65], [255, 255, 255], 1) : "#403541";
    if (isPlaying()) {
      ctx.fillRect(352, 849, 6, 22); ctx.fillRect(363, 849, 6, 22);
    } else {
      ctx.beginPath(); ctx.moveTo(355, 848); ctx.lineTo(355, 872); ctx.lineTo(372, 860); ctx.closePath(); ctx.fill();
    }
    ctx.fillStyle = controlContrast ? controlContrast.color([255, 255, 255], [21, 28, 36], .95) : "rgba(255,255,255,.92)";
    ctx.fillRect(542, 850, 4, 22);
    ctx.beginPath(); ctx.moveTo(508, 849); ctx.lineTo(530, 860); ctx.lineTo(508, 871); ctx.closePath(); ctx.fill();
  });

  layout.drawGroup(ctx, project, "footer", () => {
    ctx.fillStyle = footerContrast ? footerContrast.color([255, 255, 255], [21, 28, 36], .9) : "rgba(255,255,255,.76)";
    ctx.font = "600 14px 'Microsoft YaHei',sans-serif";
    ctx.fillText(fitText(project.footer || "", 520), 96, 1030);
  });
}
