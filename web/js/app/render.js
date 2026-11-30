// drawPreview(): repaint the 16:9 canvas for the current theme and time.
// Call it after any change that affects the picture.

import { ctx, el } from "./dom.js";
import { state, mediaDuration, isPlaying } from "./state.js";
import { sortedLyrics, parseTime } from "./project.js";
import { drawCover } from "./render-common.js";
import { drawFlow } from "./render-flow.js";
import { drawVinyl } from "./render-vinyl.js";

export function hasCustomLayout(project) {
  return Object.values(project.layouts?.[project.theme] || {}).some(t => t.x || t.y || t.scale !== 1 || !t.visible);
}

export function drawPreview() {
  const project = state.project;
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
    default:
      drawFlow();
  }
}
