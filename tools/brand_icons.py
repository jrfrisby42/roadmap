"""Flow brand icons (BRAND-ICONS-1): build the icon PNGs from the source art, and bake them into the app.

Dev-only - Pillow and numpy are NOT runtime dependencies. The app stays a two-file deploy: every icon is
base64-embedded in server.py / roadmap.html.

    python tools/brand_icons.py build <source.png>   # source art -> design/brand/*.png
    python tools/brand_icons.py embed                # design/brand/*.png -> server.py + roadmap.html

`build` reads the 2026-12 logo art (a blue rounded tile, a white slanted "f", two light-blue swooshes;
kept at C:\\Apps\\roadmap-files\\flow-logo-v2\\source-flow-new-images.png). It cuts the "f" and the
swooshes out of the big tile, drops stray specks, smooths their outlines and redraws them on a square
rounded tile in Frazil blue #0059A9. If a designer later supplies a vector version, export the PNGs
listed in OUTPUTS at those sizes into design/brand/ and run `embed`; `build` is then not needed.

`embed` rewrites, in place:
  server.py     _FAVICON_B64, _PWA_ICON_192_B64, _PWA_ICON_512_B64, _PWA_ICON_APPLE_B64, _FLOW_MARK_PNG
  roadmap.html  FLOW_LOGO_MARK and the sign-in / set-password marks (img.flow-wall-mark)
"""
import base64
import collections
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BRAND = ROOT / "design" / "brand"

TILE = (0x00, 0x59, 0xA9)       # Frazil blue (--frz-accent)
SWOOSH = (0x9A, 0xD8, 0xFA)     # the art's light blue (~#98DAFC)
WHITE = (255, 255, 255)
RADIUS = 0.20                   # tile corner radius as a share of its side
UP = 4                          # supersampling for outline smoothing

# file -> what it is
OUTPUTS = {
    "flow-mark-1024.png": "master (not served)",
    "flow-mark-128.png": "the mark in the app, portal pages and emails (shown at 22-54px)",
    "favicon.png": "/favicon.png, 64px, tuned for tab size (art larger, swooshes heavier)",
    "icon-192.png": "PWA icon (full square, opaque, art inside the maskable safe zone)",
    "icon-512.png": "PWA icon (full square, opaque, art inside the maskable safe zone)",
    "apple-touch-icon.png": "iOS home screen (full square; iOS rounds the corners)",
}


def build(src):
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    im = np.array(Image.open(src).convert("RGB")).astype(float)
    # the big tile in the source sits at x 453..1083, y 67..665; stay clear of its soft edge
    x0, x1, y0, y1 = 453 + 20, 1083 - 20, 67 + 20, 665 - 20
    crop = im[y0:y1, x0:x1]
    r, g, b = crop[..., 0], crop[..., 1], crop[..., 2]
    hard_white = (r > 225) & (g > 225) & (b > 225)
    hard_sw = (r > 110) & (r < 200) & (g > 190) & (b > 235)

    def components(mask, min_px):
        """Keep the 4-connected components of at least min_px pixels (drops stray specks)."""
        h, w = mask.shape
        seen = np.zeros_like(mask, bool)
        keep = np.zeros_like(mask, bool)
        for sy, sx in zip(*np.nonzero(mask)):
            if seen[sy, sx]:
                continue
            q = collections.deque([(sy, sx)]); seen[sy, sx] = True; pts = []
            while q:
                y, x = q.popleft(); pts.append((y, x))
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True; q.append((ny, nx))
            if len(pts) >= min_px:
                ys, xs = zip(*pts); keep[list(ys), list(xs)] = True
        return keep

    hard_white, hard_sw = components(hard_white, 2000), components(hard_sw, 2000)

    def grow(mask, px):
        m = Image.fromarray((mask * 255).astype(np.uint8))
        return np.array(m.filter(ImageFilter.MaxFilter(px * 2 + 1))) > 0

    # anti-aliased coverage from the red channel (tile r~1, swoosh r~152, white r~255), limited to a few
    # pixels around each object's solid core so the two never bleed into each other
    zone_w, zone_s = grow(hard_white, 3), grow(hard_sw, 3)
    a_white = np.where(zone_w & ~hard_sw, np.clip((r - 1) / 254, 0, 1), 0)
    a_sw = np.where(zone_s & ~zone_w, np.clip((r - 1) / 151, 0, 1), 0)
    a_white[hard_white] = 1; a_sw[hard_sw] = 1

    def smooth(alpha):
        """Upsample, blur and re-threshold: a smooth outline instead of the jagged raster edge."""
        img = Image.fromarray((alpha * 255).astype(np.uint8))
        img = img.resize((img.width * UP, img.height * UP), Image.BICUBIC).filter(ImageFilter.GaussianBlur(UP * 1.1))
        a = np.array(img).astype(float) / 255
        return np.clip((a - 0.5) * 6 + 0.5, 0, 1)

    A_W, A_S = smooth(a_white), smooth(a_sw)
    ys, xs = np.nonzero((A_W > 0.02) | (A_S > 0.02))
    A_W = A_W[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    A_S = A_S[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    art_h, art_w = A_W.shape
    art_share = max(art_w, art_h) / ((631 + 599) / 2 * UP)   # the art's share of the source tile (~0.82)

    def layer(alpha, color):
        a = Image.fromarray((alpha * 255).astype(np.uint8))
        out = Image.new("RGBA", a.size, color + (255,)); out.putalpha(a)
        return out

    def mark(size, *, share=None, radius=RADIUS, bleed=False, sw_boost=0):
        S = size * UP
        canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        mask = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(mask)
        if bleed:
            d.rectangle([0, 0, S, S], fill=255)
        else:
            d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * radius), fill=255)
        canvas.paste(Image.new("RGBA", (S, S), TILE + (255,)), (0, 0), mask)
        k = S * (share or art_share) / max(art_w, art_h)
        tw, th = max(1, round(art_w * k)), max(1, round(art_h * k))
        ox, oy = (S - tw) // 2, (S - th) // 2
        sw = A_S
        if sw_boost:
            img = Image.fromarray((sw * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(sw_boost * 2 + 1))
            sw = np.array(img).astype(float) / 255
        canvas.alpha_composite(layer(sw, SWOOSH).resize((tw, th), Image.LANCZOS), (ox, oy))
        canvas.alpha_composite(layer(A_W, WHITE).resize((tw, th), Image.LANCZOS), (ox, oy))
        return canvas.resize((size, size), Image.LANCZOS)

    BRAND.mkdir(parents=True, exist_ok=True)
    imgs = {
        "flow-mark-1024.png": mark(1024),
        "flow-mark-128.png": mark(128),
        "favicon.png": mark(64, share=min(0.9, art_share * 1.06), radius=0.22, sw_boost=UP * 3),
        # Opaque + full-bleed: a home screen fills transparent corners with black (PWA-ICON-BLEED-1),
        # and the launcher crops the square to its own shape. Art at 0.88 keeps it inside the
        # maskable safe circle (radius 0.40 of the side), so the manifest can say "any maskable".
        "icon-192.png": mark(192, bleed=True, share=art_share * 0.88).convert("RGB"),
        "icon-512.png": mark(512, bleed=True, share=art_share * 0.88).convert("RGB"),
        "apple-touch-icon.png": mark(180, bleed=True, share=art_share * 0.92).convert("RGB"),
    }
    for name, img in imgs.items():
        img.save(BRAND / name, optimize=True)
        print(f"{name:24s} {img.size[0]}x{img.size[1]}  {(BRAND / name).stat().st_size:>6} bytes")


def _b64(name):
    return base64.b64encode((BRAND / name).read_bytes()).decode("ascii")


def _sub(text, pattern, repl, want, label):
    new, n = re.subn(pattern, lambda m: repl, text)
    if n != want:
        raise SystemExit(f"{label}: expected {want} match(es), found {n} - nothing written")
    return new


GEN_NOTE = "  # GENERATED by tools/brand_icons.py embed - do not hand-edit"


def embed():
    mark = _b64("flow-mark-128.png")
    sp = ROOT / "server.py"
    s = sp.read_bytes().decode("utf-8")
    for const, name in (("_FAVICON_B64", "favicon.png"), ("_PWA_ICON_192_B64", "icon-192.png"),
                        ("_PWA_ICON_512_B64", "icon-512.png"), ("_PWA_ICON_APPLE_B64", "apple-touch-icon.png")):
        new, n = re.subn(r'(?m)^(' + const + r'\s*= )"[A-Za-z0-9+/=]*"[^\r\n]*',
                         lambda m, v=_b64(name): m.group(1) + '"' + v + '"' + GEN_NOTE, s)
        if n != 1:
            raise SystemExit(f"{const}: expected 1 match, found {n} - nothing written")
        s = new
    s = _sub(s, r"(?m)^_FLOW_MARK_PNG = 'data:image/png;base64,[A-Za-z0-9+/=]*'(?=\r?$)",
             "_FLOW_MARK_PNG = 'data:image/png;base64," + mark + "'", 1, "_FLOW_MARK_PNG")
    hp = ROOT / "roadmap.html"
    h = hp.read_bytes().decode("utf-8")
    h = _sub(h, r"var FLOW_LOGO_MARK = 'data:image/png;base64,[A-Za-z0-9+/=]*';",
             "var FLOW_LOGO_MARK = 'data:image/png;base64," + mark + "';", 1, "FLOW_LOGO_MARK")
    h = _sub(h, r'<img class="flow-wall-mark" src="data:image/png;base64,[A-Za-z0-9+/=]*"',
             '<img class="flow-wall-mark" src="data:image/png;base64,' + mark + '"', 2, "img.flow-wall-mark")
    sp.write_bytes(s.encode("utf-8"))
    hp.write_bytes(h.encode("utf-8"))
    print("embedded: server.py (favicon, PWA x3, _FLOW_MARK_PNG), roadmap.html (FLOW_LOGO_MARK, 2 wall marks)")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "build":
        build(sys.argv[2])
    elif len(sys.argv) == 2 and sys.argv[1] == "embed":
        embed()
    else:
        print(__doc__)
        sys.exit(2)
