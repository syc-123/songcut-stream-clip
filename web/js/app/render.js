// drawPreview(): repaint the 16:9 canvas for the current theme and time.
// Call it after any change that affects the picture.

import { canvas, ctx, el } from "./dom.js";
import { state, mediaDuration, isPlaying } from "./state.js";
import { sortedLyrics, parseTime } from "./project.js";
import { drawCover } from "./render-common.js";
import { drawFlow } from "./render-flow.js";
import { drawVinyl } from "./render-vinyl.js";
import { drawImmersive, drawTurntable } from "./render-portrait.js";

export function hasCustomLayout(project) {
  return window.SongcutLayout.hasCustomLayout(project);
}

/** 16:9 themes draw on 1920x1080, portrait themes on 1080x1920. */
export function syncCanvasSize(theme) {
  const { width, height } = window.SongcutPortrait.canvasSize(theme);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
}

export function drawPreview() {
  const project = state.project;
  syncCanvasSize(project.theme);
  state.layoutUi?.refresh();
  el["layout-export-note"].classList.toggle("hidden", !hasCustomLayout(project));
  const options = { lines: sortedLyrics(project), seconds: state.currentTime, duration: mediaDuration(), drawCover, parseTime };
  switch (project.theme) {
    case "center-record":
      window.SongcutCenterRecord.draw(ctx, project, options);
      break;
    case "hydrogen-player":
      window.SongcutHydrogenTheme.draw(ctx, project, { ...options, playing: isPlaying() });
      break;
    case "vinyl-player":
      drawVinyl();
      break;
    case "immersive-lyrics":
      drawImmersive();
      break;
    case "turntable-player":
      drawTurntable();
      break;
    default:
      drawFlow();
  }
}
