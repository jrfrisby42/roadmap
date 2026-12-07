"""ITEM-TOPBAR-1: on a narrow window the item page's top bar overlapped (Views/Watch slid over the crumbs).

Watch + Flag move to a row under the item title (they belong to the item); Views stays in the top bar (it
switches app views). From 641 to 1100px the search box folds into a magnifier that opens the search across
the bar, and New item shows only its plus. Frontend-only, so these are source guards on roadmap.html."""
import pathlib
import re

HTML = (pathlib.Path(__file__).resolve().parent.parent / "roadmap.html").read_text(encoding="utf-8")


def test_watch_and_flag_live_under_the_title_not_in_the_top_bar():
    assert "_acts.id='frzIpActions'; _acts.className='frz-ip-actions';" in HTML
    assert "_ipMeta.parentElement.insertBefore(_acts, _ipTitle.nextSibling);" in HTML   # ITEM-TITLE-ACTIONS-1: beside the title
    assert ".frz-beta .frz-ip-titlerow { display:flex; flex-wrap:wrap;" in HTML         # wraps under it only when there is no room
    assert ".frz-beta .frz-ip-titlerow #ipTitle { flex:1 1 320px; min-width:0; }" in HTML
    assert "badges += '<button class=\"frz-watch\" id=\"frzWatchBtn\"" not in HTML      # no longer in #frzBadges
    assert HTML.count('id="frzWatchBtn"') == 1 and HTML.count('id="frzFlagBtn"') == 1


def test_views_pill_stays_in_the_top_bar():
    assert "badges += '<button class=\"frz-watch frz-views-pill\" id=\"frzViewsPill\"" in HTML


def test_narrow_window_folds_search_and_new_item():
    block = re.search(r"@media \(min-width:641px\) and \(max-width:1100px\)\{(.*?)\n  \}", HTML, re.S).group(1)
    assert ".frz-beta .frz-searchbtn { display:inline-flex; }" in block
    assert ".frz-beta .frz-topbar .frz-search { display:none; }" in block
    assert ".frz-beta.frz-search-open .frz-topbar .frz-search { display:inline-flex; position:absolute;" in block
    assert ".frz-beta #frzNewItem .frz-newitem-lbl { display:none; }" in block
    assert 'id="frzSearchBtn" aria-label="Search items"' in HTML


def test_search_overlay_closes_on_pick_outside_click_and_slash_opens_it():
    assert "root.classList.remove('frz-search-open');   // ITEM-TOPBAR-1: close the narrow-window search after a pick" in HTML
    assert "if(e.target.closest && e.target.closest('#frzSearchSlot,#frzSearchBtn')) return;" in HTML
    assert "if(window.innerWidth<=1100) root.classList.add('frz-search-open'); si.focus();" in HTML
