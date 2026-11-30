"""Still component layers for the FFmpeg export.

Each theme element (cover, info, controls ...) is painted once as a transparent
1920x1080 layer, moved/scaled by the user's free layout, and handed to FFmpeg.
Lyrics and progress are animated with ASS (see ass.py), so they are not painted here.
"""
from functools import lru_cache
from pathlib import Path
import base64, io, json, math, re
from PIL import Image, ImageDraw, ImageColor, ImageOps, ImageFilter, ImageEnhance
from .common import (PALETTES, canvas_size, decode_image, family_font, font, label, cover_image,
                     placeholder_art, theme_of, vinyl_seconds_per_turn)
from . import hydrogen, center_record, portrait
from .hydrogen import _text, _corner, wrap_text

WIDTH, HEIGHT = 1920, 1080
SCHEMA_PATH = Path(__file__).resolve().parent.parent / 'web' / 'layout-schema.json'
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding='utf-8-sig'))['themes']
SCHEMA['center-record'] = {key:{'x':0,'y':0,'width':WIDTH,'height':HEIGHT} for key in ('cover','arm','info','lyrics','progress')}

def finite(value, default, low, high):
    try:
        number = float(value)
        return min(high, max(low, number)) if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default

def normalize_transform(spec, value):
    """One element's settings with schema defaults (mirrors normalizeTransform in layout-editor.js)."""
    value = value if isinstance(value, dict) else {}
    result = {'x': finite(value.get('x'),0,-1920,1920),
              'y': finite(value.get('y'),0,-1920,1920),
              'scale': finite(value.get('scale'),1,.25,2),
              'visible': value.get('visible') is not False}
    if spec.get('resizable'):
        result['width'] = finite(value.get('width'), spec['width'], 20, 3840)
        result['height'] = finite(value.get('height'), spec['height'], 20, 2160)
    if spec.get('texts'):
        font = value.get('font')
        result['font'] = font[:100] if isinstance(font, str) else ''
        sizes = value.get('sizes') if isinstance(value.get('sizes'), dict) else {}
        # Before an element had options, its saved sizes meant something else (schema "legacySizes").
        legacy = spec.get('legacySizes', {}) if spec.get('options') and value.get('options') is None else {}
        result['sizes'] = {}
        for key, text in spec['texts'].items():
            saved = finite(sizes.get(key), None, -1e9, 1e9)
            result['sizes'][key] = finite(saved * legacy.get(key, 1) if saved is not None else None, text['size'], 6, 300)
    if spec.get('options'):
        options = value.get('options') if isinstance(value.get('options'), dict) else {}
        result['options'] = {}
        for key, option in spec['options'].items():
            saved = options.get(key)
            result['options'][key] = ((option['default'] if saved is None else saved is not False)
                                      if option['type'] == 'boolean'
                                      else finite(saved, option['default'], option['min'], option['max']))
    return result

def normalize_layout(project):
    theme = theme_of(project)
    layouts = project.get('layouts')
    values = layouts.get(theme, {}) if isinstance(layouts, dict) else {}
    if not isinstance(values, dict): values = {}
    result = {}
    for key, spec in SCHEMA.get(theme, {}).items():
        value = values.get(key, {})
        if theme == 'vinyl-player' and key == 'arm' and values.get('arm') is None and 'cover' in result:
            cover = result['cover']; origin = SCHEMA[theme]['cover']; arm = SCHEMA[theme]['arm']
            value = {'x':cover['x']+(origin['x']-arm['x'])*(1-cover['scale']),
                     'y':cover['y']+(origin['y']-arm['y'])*(1-cover['scale']),
                     'scale':cover['scale'], 'visible':cover['visible']}
        result[key] = normalize_transform(spec, value)
    return result

def group_box(project, key, layout=None):
    """(x, y, width, height) of an element in unscaled canvas coordinates."""
    spec = SCHEMA[theme_of(project)][key]
    t = (layout or normalize_layout(project))[key]
    return spec['x'], spec['y'], t.get('width', spec['width']), t.get('height', spec['height'])

def group_font(project, key, layout=None):
    spec = SCHEMA[theme_of(project)][key]
    return (layout or normalize_layout(project))[key].get('font') or spec.get('font') or 'Microsoft YaHei'

def group_option(project, key, option, layout=None):
    spec = SCHEMA[theme_of(project)][key]
    return (layout or normalize_layout(project))[key].get('options', {}).get(option, spec.get('options', {}).get(option, {}).get('default'))

def group_size(project, key, text, layout=None):
    spec = SCHEMA[theme_of(project)][key]
    return (layout or normalize_layout(project))[key].get('sizes', {}).get(text, spec.get('texts', {}).get(text, {}).get('size', 16))

def transform_layer(layer, bounds, transform):
    result = Image.new('RGBA', layer.size)
    if not transform['visible']: return result
    box = layer.getchannel('A').getbbox()
    if not box: return result
    scale = transform['scale']
    ink = layer.crop(box)
    if scale != 1:
        ink = ink.resize((max(1,round(ink.width*scale)), max(1,round(ink.height*scale))),Image.Resampling.LANCZOS)
    x = round(bounds['x']+transform['x']+(box[0]-bounds['x'])*scale)
    y = round(bounds['y']+transform['y']+(box[1]-bounds['y'])*scale)
    # Pillow alpha_composite clips negative and off-frame destination coordinates.
    result.alpha_composite(ink,(x,y))
    return result

def flow_progress_geometry(box, current_size, remaining_size):
    """Positions inside 进度、时间与播放装饰; mirrors flowProgressGeometry in render-flow.js."""
    x, y, w, h = box
    time_baseline = y + 6 + max(current_size, remaining_size)
    left, bar_width = x + 10, max(0, w - 22)
    bar = time_baseline + 10
    return {'time_baseline': time_baseline, 'left': left, 'right': x + w - 12, 'bar_width': bar_width,
            'bar': bar, 'controls_y': max(bar + 40, (bar + y + h) / 2),
            'controls_x': [left + bar_width * f for f in (0.1774, 0.4731, 0.7724)]}


def flow_cover_art(artwork, width, height):
    """Cover for a width x height area: centre of the square picture, rounded corners."""
    width, height = max(1, round(width)), max(1, round(height))
    side = max(width, height)
    square = Image.new('RGBA', (side, side), (23, 38, 49, 255))
    square.alpha_composite(artwork.resize((side, side), Image.Resampling.LANCZOS))
    left, top = (side - width) // 2, (side - height) // 2
    art = square.crop((left, top, left + width, top + height))
    mask = Image.new('L', (width, height))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=12, fill=255)
    art.putalpha(mask)
    return art


def ambient_blur(project):
    """流光 backdrop blur in px at 1920x1080 (cover / video picture behind everything)."""
    return finite(project.get('flowAmbientBlur'), 40, 0, 100)


def clip_to_box(image, box):
    """Keep only the pixels inside an element's area (resizable elements never spill out)."""
    x, y, w, h = (round(v) for v in box)
    mask = Image.new('L', image.size)
    ImageDraw.Draw(mask).rectangle((x, y, x + w - 1, y + h - 1), fill=255)
    clipped = Image.new('RGBA', image.size)
    clipped.paste(image, (0, 0), mask)
    return clipped


@lru_cache(maxsize=1)
def _vinyl_disc():
    """494 px record face: diagonal sheen gradient plus grooves (vinyl-theme.js drawRecord)."""
    size, r = 494, 247
    stops = [(0, (11, 13, 18)), (.25, (28, 38, 56)), (.48, (8, 10, 16)), (.72, (38, 58, 98)), (1, (9, 11, 16))]
    x0, y0, dx, dy = r - 210, r - 230, 425, 460
    length = dx * dx + dy * dy
    disc = Image.new('RGBA', (size, size))
    pixels = disc.load()
    for y in range(size):
        for x in range(size):
            t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / length))
            for (a, ca), (b, cb) in zip(stops, stops[1:]):
                if t <= b:
                    f = (t - a) / (b - a)
                    pixels[x, y] = tuple(round(u + (v - u) * f) for u, v in zip(ca, cb)) + (255,)
                    break
    mask = Image.new('L', (size, size))
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    disc.putalpha(mask)
    grooves = Image.new('RGBA', (size, size))
    draw = ImageDraw.Draw(grooves)
    for ring in range(47):
        radius = 166 + ring * 1.62
        strength = 1.4 if ring % 5 == 0 else .6
        color = (180, 196, 223, round(255 * .10 * strength)) if ring % 4 == 0 else (0, 0, 0, round(255 * .19 * strength))
        draw.ellipse((r - radius, r - radius, r + radius, r + radius), outline=color, width=1)
    disc.alpha_composite(grooves)
    return disc


class LayoutRenderer:
    """Paints the still layers of one project. painters[key](seconds) -> RGBA image."""
    def __init__(self, project, duration, use_video):
        self.project=project
        self.duration=duration
        self.use_video=use_video
        self.theme=theme_of(project)
        self.layout=normalize_layout(project)
        self.colors=PALETTES[self.theme]
        self.artwork=cover_image(project.get('coverData',''),project.get('coverTransform')) or placeholder_art(self.theme)
        self.size=canvas_size(self.theme)
        self.background=self._make_background()
        # Lyrics and progress are rendered by ASS; every other element is a still painter.
        if portrait.is_portrait(self.theme):
            self.painters={key:(lambda seconds=0, key=key: portrait.paint(self.theme, key, project, self.artwork,
                                                                          self._box, self._sizes, self._text_font, label))
                           for key in self.layout if key not in ('lyrics','progress')}
            return
        prefix={'flow-player':'flow','vinyl-player':'vinyl','hydrogen-player':'hydrogen','center-record':'center'}[self.theme]
        self.painters={key:getattr(self,'_paint_'+prefix+'_'+key) for key in self.layout if key not in ('lyrics','progress')}

    # ---- helpers for themes whose elements follow their area, font and text sizes ----
    def _box(self, key):
        return group_box(self.project, key, self.layout)

    def _sizes(self, key):
        return {text: group_size(self.project, key, text, self.layout) for text in SCHEMA[self.theme][key].get('texts', {})}

    def _text_font(self, key, text, bold=False, scale=1):
        size = max(1, round(group_size(self.project, key, text, self.layout) * scale))
        return family_font(group_font(self.project, key, self.layout), size, bold, 'sans')

    def _make_background(self):
        if portrait.is_portrait(self.theme):
            return portrait.background(self.theme, self.project, self.use_video, decode_image(self.project.get('coverData','')))
        if self.theme=='center-record':
            stops=center_record.colors(self.project);small=Image.new('RGBA',(1,270))
            for y in range(270):
                t=y/269
                if t < .55:a,b,p=stops[0],stops[1],t/.55
                else:a,b,p=stops[1],(5,7,12),(t-.55)/.45
                small.putpixel((0,y),tuple(round(x+(z-x)*p) for x,z in zip(a,b))+(255,))
            return small.resize((WIDTH,HEIGHT),Image.Resampling.BILINEAR)
        if self.theme=='hydrogen-player':
            image=hydrogen.background(self.project)
            ink=hydrogen.theme_ink(self.project)['ink']
            draw=ImageDraw.Draw(image)
            for x,y in [(48,92),(534,92),(48,1020),(534,1020)]:
                draw.rectangle((x-8,y-8,x+7,y+7),fill=ink)
            for x,y in [(574,92),(1868,92),(574,1020),(1868,1020)]:
                draw.rectangle((x-8,y-8,x+8,y+8),outline=ink,width=1)
            return image
        if self.theme=='vinyl-player': return self._vinyl_background()
        return self._flow_background()

    def _paint_center_cover(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT));draw=ImageDraw.Draw(image)
        draw.ellipse((686,136,1234,684),fill=(0,0,0,55))
        draw.ellipse((700,150,1220,670),fill='#0c0d10',outline='#303036',width=3)
        for n in range(50):
            r=169+n*1.75; shade=29 if n%5==0 else 20
            draw.ellipse((960-r,410-r,960+r,410+r),outline=(shade,shade,shade+2,255),width=1)
        return image

    def _paint_center_arm(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT));draw=ImageDraw.Draw(image)
        draw.line([(960,34),(980,135),(1001,188),(1094,270)],fill='#f6f4f1',width=12,joint='curve')
        draw.ellipse((944,18,976,50),fill='#f8f7f5')
        draw.polygon([(1083,254),(1101,251),(1127,273),(1110,291)],fill='#f8f7f5')
        return image

    def _paint_center_info(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT));draw=ImageDraw.Draw(image)
        for value,y,size,color in [(self.project.get('title') or '未命名歌曲',715,44,'#f4f1ef'),(self.project.get('artist') or '未填写主播',778,25,'#b8abb0')]:
            chosen=font('sans',size);text=hydrogen.wrap_text(value,chosen.getlength,1000,1)[0]
            draw.text((960,y),text,font=chosen,fill=color,anchor='mt')
        return image


    def _vinyl_background(self, seconds=0):
        colors = self.project.get("vinylBackgroundColors")
        if not (isinstance(colors, list) and len(colors) == 3 and all(
                isinstance(value, str) and len(value) == 7 and value.startswith("#") for value in colors)):
            colors = ["#102553", "#183d79", "#5b71bd"]
        image = None
        if self.project.get("vinylBackgroundMode") == "custom-image":
            data_uri = self.project.get("vinylBackgroundData", "")
            if data_uri and "," in data_uri:
                try:
                    raw = base64.b64decode(data_uri.split(",", 1)[1], validate=True)
                    with Image.open(io.BytesIO(raw)) as source:
                        image = ImageOps.fit(source.convert("RGBA"), (WIDTH, HEIGHT), Image.Resampling.LANCZOS)
                    image = Image.alpha_composite(image, Image.new("RGBA", (WIDTH, HEIGHT), (5, 13, 29, 59)))
                except (ValueError, OSError):
                    image = None
        if image is None:
            stops = [ImageColor.getrgb(value) for value in colors]
            low = Image.new("RGBA", (480, 270))
            pixels = low.load()
            for y in range(270):
                for x in range(480):
                    position = ((x / 479) * WIDTH * WIDTH + (y / 269) * HEIGHT * HEIGHT) / (WIDTH * WIDTH + HEIGHT * HEIGHT)
                    if position <= .56:
                        first, second, part = stops[0], stops[1], position / .56
                    else:
                        first, second, part = stops[1], stops[2], (position - .56) / .44
                    pixels[x, y] = tuple(round(a + (b - a) * part) for a, b in zip(first, second)) + (255,)
            image = low.resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)

        return image

    def _flow_background(self, seconds=0):
        stops = [ImageColor.getrgb(value) for value in
                 hydrogen.normalize_settings(self.project)["hydrogenBackgroundColors"]]
        wash = Image.new("RGBA",(480,270))
        pixels = wash.load()
        for y in range(270):
            for x in range(480):
                position = (x * 4 * WIDTH + y * 4 * HEIGHT) / (WIDTH**2 + HEIGHT**2)
                if position < .56:
                    first,second,amount=stops[0],stops[1],position/.56
                else:
                    first,second,amount=stops[1],stops[2],(position-.56)/.44
                pixels[x,y]=tuple(round(a+(b-a)*min(1,amount)) for a,b in zip(first,second))+(204,)
        wash=wash.resize((WIDTH,HEIGHT),Image.Resampling.BILINEAR)
        if self.use_video:
            image=wash
        else:
            artwork = cover_image(self.project.get("coverData", ""))
            ambient=Image.new("RGBA",(WIDTH,HEIGHT),(23,38,49,255))
            if artwork is not None:
                source=ImageOps.fit(artwork,(WIDTH,HEIGHT),Image.Resampling.LANCZOS)
                blur=ambient_blur(self.project)
                if blur: source=source.filter(ImageFilter.GaussianBlur(blur))
                source=ImageEnhance.Color(source).enhance(.75)
                ambient.alpha_composite(source)
            image=Image.alpha_composite(ambient,wash)

        return image

    # ---- 流光播放器: every element follows its area, font and text sizes ----------
    def _flow(self, key):
        return group_box(self.project, key, self.layout)

    def _flow_font(self, key, text, bold=False, scale=1):
        size = max(1, round(group_size(self.project, key, text, self.layout) * scale))
        fallback = 'time' if SCHEMA['flow-player'][key].get('font') == 'Consolas' else 'sans'
        return family_font(group_font(self.project, key, self.layout), size, bold, fallback)

    def _paint_flow_cover(self, seconds=0):
        x, y, w, h = self._flow('cover')
        image = Image.new('RGBA', (WIDTH, HEIGHT))
        image.alpha_composite(flow_cover_art(self.artwork, w, h), (x, y))
        ImageDraw.Draw(image).rounded_rectangle((x - 1, y - 1, x + w, y + h), radius=12,
                                                outline=(255, 255, 255, 71), width=1)
        return image

    def _paint_flow_info(self, seconds=0):
        x, y, w, h = self._flow('info')
        image = Image.new('RGBA', (WIDTH, HEIGHT)); draw = ImageDraw.Draw(image)
        inner = max(0, w - 20)
        size = lambda text: group_size(self.project, 'info', text, self.layout)
        title_baseline = y + 8 + size('title')
        line_baseline = title_baseline + 14 + max(size('artist'), size('album'))
        label(draw, (x + 6, title_baseline), self.project.get("title") or "未命名歌曲",
              self._flow_font('info', 'title', True), (255, 255, 255, 209), inner)
        label(draw, (x + 6, line_baseline), self.project.get("artist") or "未填写主播",
              self._flow_font('info', 'artist'), (255, 255, 255, 168), inner * 360 / 560)
        label(draw, (x + w - 16, line_baseline), self.project.get("album") or "歌回切片 / SIDE A",
              self._flow_font('info', 'album', True), (255, 255, 255, 204), inner * 260 / 560, anchor="rs")
        return image

    def _paint_flow_footer(self, seconds=0):
        x, y, w, h = self._flow('footer')
        image = Image.new('RGBA', (WIDTH, HEIGHT))
        label(ImageDraw.Draw(image), (x + 6, y + 10 + group_size(self.project, 'footer', 'footer', self.layout)),
              self.project.get("footer") or "", self._flow_font('footer', 'footer', True), (255, 255, 255, 194),
              max(0, w - 15))
        return image

    def _flow_progress_static(self):
        """Track and playback decoration of 进度、时间与播放装饰 (times and fill are ASS)."""
        image = Image.new('RGBA', (WIDTH, HEIGHT)); draw = ImageDraw.Draw(image)
        g = flow_progress_geometry(self._flow('progress'), group_size(self.project, 'progress', 'current', self.layout),
                                   group_size(self.project, 'progress', 'remaining', self.layout))
        left, width = g['left'], g['bar_width']
        draw.rectangle((left, g['bar'], left + width - 1, g['bar'] + 2), fill=(255, 255, 255, 97))
        prev, play, nxt = g['controls_x']; cy = g['controls_y']
        dim, bright = (255, 255, 255, 133), (255, 255, 255, 235)
        draw.rectangle((prev - 19, cy - 10, prev - 16, cy + 11), fill=dim)
        draw.polygon(((prev + 19, cy - 11), (prev - 3, cy), (prev + 19, cy + 11)), fill=dim)
        draw.ellipse((play - 29, cy - 29, play + 29, cy + 29), fill=(255, 248, 244, 255))
        # A video plays while it is exported, so show the pause symbol (as the preview does when playing).
        draw.rectangle((play - 8, cy - 11, play - 3, cy + 10), fill="#403541")
        draw.rectangle((play + 3, cy - 11, play + 8, cy + 10), fill="#403541")
        draw.polygon(((nxt - 19, cy - 11), (nxt + 3, cy), (nxt - 19, cy + 11)), fill=bright)
        draw.rectangle((nxt + 15, cy - 10, nxt + 18, cy + 11), fill=bright)
        return image

    def progress_layer(self):
        """Static part of the progress element; the moving bar and times come from ASS."""
        if self.theme == 'flow-player':
            return self._flow_progress_static()
        if portrait.is_portrait(self.theme):
            return portrait.progress_layer(self.theme, self._box('progress'), self._sizes('progress'))
        image = Image.new('RGBA', (WIDTH, HEIGHT)); draw = ImageDraw.Draw(image)
        if self.theme == 'vinyl-player':
            draw.rectangle((110, 946, 1810, 949), fill=(244, 249, 255, 102))
        elif self.theme == 'hydrogen-player':
            draw.rectangle((78, 724, 497, 740), outline=hydrogen.theme_ink(self.project)['ink'], width=1)
        return image

    def _paint_vinyl_cover(self, seconds=0):
        """Record body; mirrors drawRecord() in web/js/lib/vinyl-theme.js at angle 0.

        Only the label art rotates in the export (FFmpeg rotate); the preview also turns
        the record sheen, which is too subtle to be worth a full-disc rotating layer.
        """
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        cx,cy=550,510
        shadow=Image.new('RGBA',(WIDTH,HEIGHT))
        ImageDraw.Draw(shadow).ellipse((cx-256,cy+18-256,cx+256,cy+18+256),fill=(0,0,0,122))
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(21)))
        draw=ImageDraw.Draw(image)
        draw.ellipse((cx-256,cy-256,cx+256,cy+256),fill='#0d111a')
        image.alpha_composite(_vinyl_disc(),(cx-247,cy-247))
        art=self.artwork.resize((300,300),Image.Resampling.LANCZOS)
        period=vinyl_seconds_per_turn(self.project.get('vinylSecondsPerTurn'))
        if period:
            art=art.rotate(-360*((max(0,seconds)%period)/period),resample=Image.Resampling.BICUBIC)
        mask=Image.new('L',(300,300));ImageDraw.Draw(mask).ellipse((0,0,299,299),fill=255)
        image.paste(art,(400,360),mask)
        ImageDraw.Draw(image).ellipse((399,359,701,661),outline=(241,230,208,184),width=5)
        return image

    def _paint_vinyl_arm(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        points=((448,185),(610,300),(735,327))
        shadow=Image.new('RGBA',(WIDTH,HEIGHT));sd=ImageDraw.Draw(shadow)
        sd.line([(x,y+4) for x,y in points],fill=(0,0,0,140),width=17,joint='curve')
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)))
        draw=ImageDraw.Draw(image)
        draw.line(points,fill="#e7e9ed",width=17,joint="curve")
        x,y=points[-1];draw.ellipse((x-8,y-8,x+8,y+8),fill="#e7e9ed")   # round line cap
        draw.ellipse((430,167,466,203),fill="#dce1e9")
        draw.ellipse((440,177,456,193),fill="#1c2536")
        draw.rectangle((728,314,767,340),fill="#f6f7f8")
        return image

    def _paint_vinyl_info(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        draw=ImageDraw.Draw(image)
        label(draw, (1055, 170), self.project.get("title") or "未命名歌曲", font("sans_bold", 48), self.colors["title"], 670)
        label(draw, (1058, 220), self.project.get("artist") or "未填写主播", font("sans", 25), self.colors["artist"], 665)
        label(draw, (1058, 258), self.project.get("album") or "歌回切片", font("sans", 20), self.colors["album"], 670)
        return image

    def _paint_vinyl_controls(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        draw=ImageDraw.Draw(image)
        draw.polygon(((876, 994), (854, 1008), (876, 1022)), fill=(255, 250, 244, 230))
        draw.rectangle((850, 995, 854, 1022), fill=(255, 250, 244, 230))
        draw.ellipse((927, 975, 993, 1041), fill=(255, 250, 244, 230))
        draw.rounded_rectangle((951, 993, 957, 1022), radius=3, fill="#223657")
        draw.rounded_rectangle((963, 993, 969, 1022), radius=3, fill="#223657")
        draw.polygon(((1044, 994), (1066, 1008), (1044, 1022)), fill=(255, 250, 244, 230))
        draw.rectangle((1067, 995, 1071, 1022), fill=(255, 250, 244, 230))
        return image

    def _paint_vinyl_footer(self, seconds=0):
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        draw=ImageDraw.Draw(image)
        label(draw, (110, 1022), self.project.get("footer") or "", font("sans", 18), (238, 246, 255, 148), 500)
        return image

    def _hydrogen_canvas(self):
        image=Image.new('RGBA',(WIDTH,HEIGHT))
        return image,ImageDraw.Draw(image),hydrogen.theme_ink(self.project)

    def _paint_hydrogen_cover(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas()
        draw.rectangle((78,130,497,549),fill='#172631')
        image.alpha_composite(self.artwork.resize((420,420),Image.Resampling.LANCZOS),(78,130))
        for x,y,dx,dy in [(64,116,1,1),(512,116,-1,1),(64,564,1,-1),(512,564,-1,-1)]:
            _corner(draw,x,y,dx,dy,color=palette['ink'])
        return image

    def _paint_hydrogen_header(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas(); ink=palette['ink']; project=self.project
        _text(draw,project.get("artist") or "主播名称",48,26,32,font,310,ink,bold=True)
        title = project.get("title") or "未命名歌曲"
        header_font = font("sans_bold",16)
        header_title = wrap_text(re.sub(r"\s+"," ",str(title)).strip() or "未命名歌曲",header_font.getlength,316,1)[0]
        header_width = max(100,math.ceil(header_font.getlength(header_title))+44)
        for x,y,dx,dy in [(398,30,1,1),(398,58,1,-1),(398+header_width,30,-1,1),(398+header_width,58,-1,-1)]:
            _corner(draw,x,y,dx,dy,7,color=ink)
        header_ink = Image.new("RGBA",(math.ceil(header_font.getlength(header_title))+8,40))
        ImageDraw.Draw(header_ink).text((4,4),header_title,font=header_font,fill=ink,anchor="lt")
        header_box = header_ink.getchannel("A").point(lambda alpha:255 if alpha >= 128 else 0).getbbox()
        if header_box:
            image.alpha_composite(header_ink,(math.floor(398+header_width/2-(header_box[0]+header_box[2])/2+.5),
                                             math.floor(44-(header_box[1]+header_box[3])/2+.5)))
        return image

    def _paint_hydrogen_info(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas(); ink=palette['ink']; project=self.project
        title = project.get('title') or '未命名歌曲'
        title_size = 32
        while title_size > 22 and font("sans_bold",title_size).getlength(title) > 402:
            title_size -= 1
        draw.rectangle((78,588,82,622),fill=ink)
        _text(draw,title,96,588,title_size,font,402,ink,bold=True)
        metadata = " / ".join(str(value) for value in [project.get("artist") or "未填写主播",project.get("album")] if value)
        _text(draw,metadata,78,642,14,font,420,palette['muted'])
        return image

    def _paint_hydrogen_controls(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas(); ink=palette['ink']
        draw.line([(185,804),(150,825),(185,846)],fill=ink,width=2)
        draw.line([(395,804),(430,825),(395,846)],fill=ink,width=2)
        draw.rectangle((278,802,279,847),fill=ink)
        draw.rectangle((307,802,308,847),fill=ink)
        return image

    def _paint_hydrogen_volume(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas(); ink=palette['ink']
        draw.rectangle((78,908,497,924),outline=ink,width=1)
        draw.rectangle((79,909,496,923),fill=ink)
        _text(draw,"VOLUME",78,930,15,font,color=ink,mono=True)
        _text(draw,"100",464,930,15,font,color=ink,mono=True)
        return image

    def _paint_hydrogen_footer(self, seconds=0):
        image,draw,palette=self._hydrogen_canvas(); muted=palette['muted']
        _text(draw,self.project.get("footer") or "CREATED LOCALLY",78,1041,13,font,650,muted,mono=True)
        _text(draw,"1920 x 1080 / LYRIC VIDEO",1564,1041,13,font,300,muted,mono=True)
        return image
