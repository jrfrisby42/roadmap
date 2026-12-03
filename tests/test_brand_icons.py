"""BRAND-ICONS-1 (J.R. 2026-12-02): the new Flow logo - a Frazil-blue tile with the white "f" - replaces the
old f-mark everywhere (favicon, PWA icons, emails, portal pages, masthead, sign-in), and the expanded
masthead + User Manual show the tile with "Flow" as live text instead of the wordmark image.

The PNGs live in design/brand/ and `tools/brand_icons.py embed` bakes them into server.py + roadmap.html;
these tests check the served icons are the right shapes and that every embedded copy matches design/brand/."""
import base64
import pathlib
import re
import struct

import server

ROOT = pathlib.Path(__file__).resolve().parent.parent
BRAND = ROOT / "design" / "brand"
HTML = (ROOT / "roadmap.html").read_text(encoding="utf-8")


def _png_info(data: bytes):
    """(width, height, colour type) from the PNG header. Colour type 6 = RGBA, 2 = RGB."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h, _depth, ctype = struct.unpack(">IIBB", data[16:26])
    return w, h, ctype


def test_served_icons_have_the_right_sizes(client):
    for path, size, ctype in (("/favicon.png", 64, 6), ("/icon-192.png", 192, 2), ("/icon-512.png", 512, 2),
                              ("/apple-touch-icon.png", 180, 2), ("/brand-mark.png", 128, 6)):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png", path
        assert _png_info(r.content) == (size, size, ctype), path   # square; home-screen icons opaque (full bleed)


def test_home_screen_icons_are_opaque_and_maskable(client):
    # PWA-ICON-BLEED-1: see-through corners showed as black on a phone's home screen.
    icons = client.get("/manifest.webmanifest").json()["icons"]
    assert [i["src"] for i in icons] == ["/icon-192.png", "/icon-512.png"]
    assert all(i["purpose"] == "any maskable" for i in icons)
    for i in icons:
        assert _png_info(client.get(i["src"]).content)[2] == 2, i["src"]      # RGB: nothing to fill with black


def test_served_icons_are_the_design_brand_files(client):
    for path, name in (("/favicon.png", "favicon.png"), ("/icon-192.png", "icon-192.png"),
                       ("/icon-512.png", "icon-512.png"), ("/apple-touch-icon.png", "apple-touch-icon.png"),
                       ("/brand-mark.png", "flow-mark-128.png")):
        assert client.get(path).content == (BRAND / name).read_bytes(), f"{path}: run tools/brand_icons.py embed"


def test_every_copy_of_the_mark_is_the_same_png():
    mark = base64.b64encode((BRAND / "flow-mark-128.png").read_bytes()).decode()
    assert server._FLOW_MARK_PNG == "data:image/png;base64," + mark                  # portal pages + emails
    assert re.search(r"var FLOW_LOGO_MARK = 'data:image/png;base64,([^']+)';", HTML).group(1) == mark
    walls = re.findall(r'<img class="flow-wall-mark" src="data:image/png;base64,([^"]+)"', HTML)
    assert walls == [mark, mark]                                                     # sign-in + set-password


def test_masthead_and_manual_use_the_tile_plus_text():
    assert "FLOW_LOGO_FULL" not in HTML                                              # no wordmark image left
    lockup = """'<span class="frz-logo frz-logo-full frz-lockup"><img src="'+FLOW_LOGO_MARK+'" alt=""><span class="frz-lockup-word">Flow</span></span>'+"""
    assert HTML.count(lockup) == 2                                                   # rail brand + top-bar brand
    assert HTML.count("""'<span class="frz-man-lock"><img src="'+FLOW_LOGO_MARK+'" alt=""><span>Flow</span></span>'+""") == 2
    word_css = re.search(r"\.frz-beta \.frz-lockup-word \{([^}]*)\}", HTML).group(1)
    assert "color:#0059A9" in word_css and "font-weight:900" in word_css             # light: the tile's blue
    assert "body.dark-mode .frz-beta .frz-lockup-word { color:var(--frz-text); }" in HTML   # dark: the theme text


def test_email_mark_keeps_its_white_box():
    html = server._intake_email_html({"name": "X", "description": ""}, [], "Head", "Intro", "CTA", "https://x/y")
    assert 'background:#ffffff;border-radius:7px;padding:4px;vertical-align:middle"><img src="' in html
    assert "/brand-mark.png" in html


def test_sign_in_name_is_two_tone():
    # BRAND-TWOTONE-1: "Frazil" in Frazil blue, "Flow" in navy, like the other Frazil tools.
    assert '<span style="color:#0059A9">Frazil</span> Flow</h1>' in HTML
    assert 'font-weight:900;color:#14283F;margin:0"><span' in HTML
