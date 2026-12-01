# 开发说明

## 目录结构

```
启动制作台.bat / 关闭制作台.bat   启动、关闭本机服务（python -m studio.launch / python -m studio.close）
web/                            浏览器页面（由本机服务直接提供，没有构建步骤）
  index.html, styles.css
  layout-schema.json            各主题可排版元素的原始位置（前后端共用）；cover-16x9 等是视频封面的四种尺寸
  fonts/                        自带开源字体：fonts.json（清单）、fonts.css（@font-face）、licenses/
  js/lib/                       可单独测试的小模块（经典脚本，同时支持 Node require）
  js/app/                       编辑器本体（ES modules，入口 main.js）
studio/                         Python 包：本机服务 + 视频导出
tests/js/                       node --test
tests/py/                       python -m unittest（含真实 FFmpeg 端到端导出）
tests/parity/                   预览 ↔ 导出一致性测试（Playwright + FFmpeg）
tests/ui/                       界面冒烟测试：在真实页面里导入素材并导出 MP4
examples/                       示例歌词
docs/history/                   早期各功能的设计记录（描述的是当时的实现，仅供参考）
```

### web/js/app（编辑器）

| 模块 | 职责 |
|---|---|
| `main.js` | 启动：载入草稿、绑定事件、首次绘制、播放循环；`window.SongcutStudio` 自动化钩子 |
| `state.js` | 共享的可变状态（`state.project`、当前媒体、当前时间、导出状态） |
| `dom.js` | 固定的页面元素引用；缺少元素会在启动时直接报错 |
| `project.js` | 项目默认值、导入 JSON 的规范化（旧主题迁移）、时间工具（纯函数） |
| `draft.js` | IndexedDB 草稿自动保存 |
| `render.js` | `drawPreview()` 按主题分发 |
| `render-flow.js` / `render-vinyl.js` / `render-common.js` | 流光、黑胶的预览绘制和共用绘图工具；氢音、居中唱片在 `js/lib/` |
| `render-portrait.js` | 竖屏主题（沉浸歌词、唱机）的预览绘制；版式常量和时间计算在 `js/lib/portrait-themes.js` |
| `backgrounds.js` | 流光 / 黑胶共用的动态背景和自动深浅色 |
| `ui.js` | 让面板控件与项目保持一致 |
| `transport.js` | 播放条、进度、逐帧重绘 |
| `lyrics-editor.js` | 歌词时间线面板 |
| `bindings.js` | 素材、歌曲信息、画面拖动、主题设置的事件绑定 |
| `export.js` | 保存 / 导入 JSON、导出 PNG、导出视频（勾选时附带封面 JPEG） |
| `cover.js` | 视频封面模式：切换、绘制（预览和导出共用 `drawCoverTo`）、底图拖动 / 取帧、样式面板、PNG / JPG 导出 |

### studio（本机服务与导出）

| 模块 | 职责 |
|---|---|
| `launch.py` | 启动器：先检查端口上是新版、旧版还是其他程序，必要时关闭旧版，确认服务可用后再打开浏览器 |
| `server.py` | HTTP 服务（只监听 127.0.0.1）、导出任务的生命周期；`/api/status` 带 `app` / `version` 标识 |
| `export.py` | **唯一的导出管线**：静态图层 + ASS 动画交给 FFmpeg 合成 |
| `layers.py` | 用 Pillow 把每个主题元素画成透明图层，按自由排版移动 / 缩放 |
| `ass.py` | 把歌词和进度动画写成 ASS 字幕，由 libass 在 FFmpeg 里逐帧渲染 |
| `contrast.py` | 动态背景亮度采样（自动深浅色） |
| `common.py` | 字体（含 `web/fonts` 自带字体）、时间解析、调色板、封面裁切 |
| `hydrogen.py` / `center_record.py` | 氢音、居中唱片的配色与歌词运动曲线 |
| `portrait.py` | 竖屏主题的版式常量、逐字填充和滚动计算、静态图层绘制 |

## 导出是怎么做的

```
项目 JSON ──► layers.py ──► 背景 PNG + 各元素透明 PNG（按排版移动/缩放）
          └─► ass.py    ──► layout-lyrics.ass / layout-progress.ass
原视频 / 封面 / 动态背景 ┐
                         ├─► FFmpeg filter graph（overlay + rotate + ass） ──► MP4
上述 PNG 与 ASS ─────────┘
```

视频帧不经过 Python，所以导出速度主要取决于 FFmpeg 编码。帧率：封面区域用视频画面时 60 帧，用音频加封面时 30 帧（`export.py` 中的 `VIDEO_FPS` / `STILL_FPS`）。

HTTP 接口见 `studio/server.py` 顶部注释。

## 预览和导出是两套绘制

每个主题都画了两遍：浏览器里用 Canvas（`web/js/app/render-*.js`、`web/js/lib/hydrogen-theme.js`、`center-record.js`），导出时用 Pillow + ASS（`studio/layers.py`、`studio/ass.py`）。**改主题外观时两边都要改。**对应关系：

| 主题 | 预览 | 导出 |
|---|---|---|
| 流光播放器 | `render-flow.js` | `layers.py` `_paint_flow_*`，`ass.py` `_add_player_lyrics` |
| 黑胶歌词 | `render-vinyl.js`、`lib/vinyl-theme.js` | `layers.py` `_paint_vinyl_*`，`ass.py` `_add_vinyl_lyrics` |
| 氢音播放器 | `lib/hydrogen-theme.js` | `layers.py` `_paint_hydrogen_*`，`hydrogen.py`，`ass.py` `_add_hydrogen_lyrics` |
| 居中唱片 | `lib/center-record.js` | `layers.py` `_paint_center_*`，`center_record.py`，`ass.py` |
| 沉浸歌词（竖屏） | `render-portrait.js` `drawImmersive`，`lib/portrait-themes.js` | `portrait.py`（版式常量、`immersive_layout`、`paint`），`ass.py` `_add_portrait_lyrics` / `_add_portrait_progress` |
| 唱机（竖屏） | `render-portrait.js` `drawTurntable`，`lib/portrait-themes.js` | `portrait.py`（`paint`、`_vinyl`），`ass.py` `_add_portrait_lyrics` / `_add_portrait_progress` |

竖屏主题的每个元素都是自由排版元素（`layout-schema.json` 里的 `immersive-lyrics` / `turntable-player`）。`portrait-themes.js` 的 `infoLayout` / `lyricFrame` / `progressLayout` / `controlsLayout` / `footerLayout` 把元素区域、字号和选项换算成绘制位置，`portrait.py` 里有同名的 Python 版本，两边要一起改；默认区域正好得到原来的固定版式。`"clip": false` 让可调大小的元素不裁到区域内（沉浸歌词封面的阴影）。

竖屏主题的画布是 1080×1920：JS 用 `SongcutPortrait.canvasSize(theme)`，Python 用 `common.canvas_size(theme)`，ASS 头的 `PlayResX/Y` 和 FFmpeg 的缩放都按它来。`portrait-themes.js` 和 `portrait.py` 里的版式常量、逐字填充（`lineFill` / `line_fill`）、滚动位置（`immersiveLayout` / `immersive_layout`）要保持一模一样。导出的逐字填充是 ASS 的 `\t(\clip)`，每行一段；Pillow 画半透明线条时要用 `ImageDraw.Draw(image, "RGBA")`，否则会直接替换像素、把下面的内容挖空。

漏改一边会被 `tests/parity` 发现：它用同一个项目在同一时刻分别截取预览和成片画面，按区域比较。

两个容易踩的坑（都已在 `ass.py` / `export.py` 处理）：

- **字号**：Canvas 和 Pillow 按 em 定字号，libass 的 `\fs` 按字体整行高度（ascent + descent）定字号，雅黑约 1.32 em。ASS 里用 `ass_size(px)` 换算，用 `_text()` 按 Canvas 基线定位。
- **半透明**：FFmpeg 的 `ass` 滤镜画在透明画布上时会把半透明文字的 alpha 平方。导出时每个 ASS 文件在不透明黑底上渲染两遍（原色一遍、全白一遍），再 `alphamerge` + `unpremultiply` 还原真实透明度。

已知差异：黑胶唱片的光泽在预览中随唱片转动，成片里只有中央封面转动。

### 流光播放器的元素区域、字体、字号

`web/layout-schema.json` 里标了 `"resizable": true` 的元素可以改宽高；带 `"texts"` 的元素可以选字体、按段设字号（默认值也写在这里）。保存的设置是 `layouts["flow-player"][元素] = {x, y, scale, visible, width, height, font, sizes}`，前端 `normalizeTransform()`、后端 `normalize_transform()` 负责补默认值。

两边的排版公式一一对应，改一边必须改另一边：

| 元素 | 预览 | 导出 |
|---|---|---|
| 封面 | `render-flow.js` cover | `layers.flow_cover_art`、`export.py` 视频裁切 |
| 歌曲信息 / 页脚 | `render-flow.js` info / footer | `layers._paint_flow_info` / `_paint_flow_footer` |
| 歌词 | `render-flow.js` lyrics | `ass._flow_lyrics_frame` + `_add_player_lyrics` |
| 进度、时间与播放装饰 | `flowProgressGeometry()` | `layers.flow_progress_geometry()`、`ass._add_flow_progress` |

字体列表来自 `GET /api/fonts`（`common.system_fonts()` 扫描 Windows 字体目录）。导出时把选中的字体文件复制到任务目录的 `fonts/`，通过 `ass=...:fontsdir=fonts` 交给 libass。

## 导出的线程

FFmpeg 的滤镜图（`-filter_complex_threads`）和源视频 / 背景视频的解码按 CPU 核心数开线程（`export.export_threads()`，2–16）。逐帧重复读取的静态 PNG 输入仍然各用 1 个解码线程：它们解码很快，每个输入一个线程池只会多占内存。字幕（libass）渲染和滤镜之间的串行部分本身不能并行，所以提速不会和核心数成正比。多线程不改变输出：改动前后导出的视频逐帧完全相同。

## 静态图层

- 歌词、动态封面等会动的元素之前的所有静态图层，在 Python 里直接画进 `layout-background.png`（底图本身是静态图时）。
- 其余连续的静态图层照旧合成成批次图，再裁到有内容的区域：四周留 8 px，坐标和尺寸取偶数，让色度下采样对齐。叠加时放回原位，完全透明的图层直接去掉。对比度自适应的图层保持整张，因为它的亮度遮罩是整张的。
- 静态图只作为一帧输入、解码一次：叠加时靠 `eof_action=repeat` 重复这一帧；需要逐帧的（底图、旋转的封面）用 `hold()`（`loop` + `settb=1/fps` + `setpts=N`）。注意必须先 `settb`：PNG 的时间基是 1/25 秒，放不下 1/30 或 1/60 秒的步长。
- 例外：画面来源是视频、且底图是静态图时（黑胶、氢音、居中唱片、唱机），底图仍用 `-loop 1` 逐帧读取。用 `hold()` 时，字幕层在 60 fps 下会早一帧（逐帧对比发现的）。
- 以上优化不改变输出：6 个主题 × 封面 / 视频两种来源，和优化前的导出逐帧完全相同。

## 沉浸歌词的背景和歌词层

- 背景是缓慢流动的色块（`fluidColor` / `fluid_color`，参数在 `FLUID_BLOBS`）。导出时 FFmpeg 用 `geq` 在 45×80、15 fps、16 位精度下算出同一个公式（`portrait.fluid_geq`，有测试逐像素比对），放大后转成 YUV 时自动抖动。注意：16 位转 RGB **不会**抖动，所以 8 位流程是 `gbrp16 → yuv444p → rgba`。预览则在小画布上算同一公式，再叠一层零均值的细噪点。
- 模糊背景层：画面来源是视频且 `immersiveVideoBackdrop` 没关时，用正在播放的视频；否则用封面。两者都在一半尺寸下按 `immersiveBackdropBlur / 2` 模糊、乘 0.82、以 45% 叠在色块上。预览画得比画布大一圈，避免边缘透出；导出时视频用 FFmpeg 的 `gblur`，封面用 Pillow 预先画好。
- 编码：这个主题用 CRF 16 和 `aq-mode=3`；勾选 10-bit 时整条合成链用 `yuv444p10`，输出 `yuv420p10le`（High 10）。
- 歌词分两层：当前句一层（`layout-lyrics.ass`，和以前一样）；其他句另一层（`layout-lyrics-dim.ass`），用背景色调（`dimTint`）并加模糊。这一层的透明度乘上 `layout-lyrics-mask.png`，在歌词区域上下边缘逐像素淡出。它总是模糊的，所以在一半尺寸下渲染，只裁出歌词区域放大叠加。libass 的 `\blur` 按输出像素算，所以这个文件里的模糊值减半。
- 换句时 `immersiveLayout` 给每句一个 `active`（0…1），在 0.3 秒内从上一状态过渡到新状态：`active` 部分画在当前层，其余部分画在暗层。

## 视频封面

封面完全在浏览器里绘制：预览和导出的 PNG / JPG 用的是同一个 `drawCoverTo()`，所以不需要 Python 那一套和一致性测试。

- 设置在 `project.cover`（`cover-styles.js` 的 `normalizeCover`）；文字样式字段、一键风格、按文字语种选字体、带效果的文字绘制（`drawStyledText`）、线框都在 `js/lib/cover-styles.js`。
- 位置、区域大小、字体、字号复用自由排版：`layout-schema.json` 里的 `cover-16x9` / `cover-4x3` / `cover-3x4` / `cover-9x16` 是四个“伪主题”。封面模式下，排版编辑器拿到的是 `coverView()`：同一个项目对象，只是 `theme` 换成当前封面尺寸。
- 画布不会主动加载 `@font-face` 字体，所以用到自带字体前会先 `document.fonts.load()`，加载完再重绘；导出前会等字体就绪。
- 嵌入 MP4：导出请求带 `embedCover`（JPEG data URI，`server.validate_export_request` 校验）。正常合成完成后，`export.embed_cover()` 用 `-c copy` 把它作为 `attached_pic` 流加进去，不重新编码。
- 可调粗细的字体（文件名带 `-VF`）不进 Python 字体表：Pillow 和 libass 会用它们最细的默认字重，和预览对不上。

## 测试

```bat
:: Python（需要 Pillow；装了 FFmpeg 时会额外跑真实导出）
python -m unittest discover -s tests/py -v

:: 前端小模块
node --test "tests/js/*.test.js"

:: 预览 ↔ 导出一致性、界面冒烟测试（需要 FFmpeg、Chrome / Edge）
pip install -r requirements-dev.txt
python -m unittest discover -s tests/parity -v
python -m unittest discover -s tests/ui -v
```

一致性测试会把每个对比画面写到 `tests/parity/output/`：`*-preview.png`、`*-export.png`、`*-diff.png`，以及各区域的差异分数 `report.json`。Chrome 和 libass 的文字抗锯齿本来就略有差别，所以设置了容差（默认 10，可以用环境变量 `SONGCUT_PARITY_TOLERANCE` 调整）。超过容差的区域会列在失败信息里。

静态检查（可选）：

```bat
npm install
npm run lint
```

## 约定

- 导出相关的错误信息直接显示给用户，写中文、说明怎么解决。
- 素材只发往 `127.0.0.1` 的本机服务；POST 接口会拒绝其他来源（Origin）。
- 项目 JSON 永远向后兼容：旧字段在 `normalizeProject()`（前端）和 `theme_of()` / `normalize_layout()`（后端）里迁移，不要直接报错。
