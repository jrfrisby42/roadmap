"""LIST-SECOND-CLICK-1: in the List, a click on the row whose side panel is already open opens the item page.

Frontend-only, so a source guard on the List panel's row-click interceptor in roadmap.html."""
import pathlib

HTML = (pathlib.Path(__file__).resolve().parent.parent / "roadmap.html").read_text(encoding="utf-8")


def test_second_click_on_the_open_row_opens_the_item_page():
    i = HTML.index("function _frzWireListPanel(){")
    body = HTML[i:i + 4000]
    second = body.index("if(state.panelId===_rid && !e.target.closest('a,button,select,input,textarea,[contenteditable=\"true\"]')){ openItem(_rid); return; }")
    assert second < body.index("frzOpenPanel(_rid);")      # checked before the panel (re)opens
