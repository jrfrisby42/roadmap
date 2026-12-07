"""RPT-BASIS-1: Reports' Show picker picks the item set, and a parked status is not open work.

Frontend-only logic, so these are source guards on roadmap.html (the shell's Reports module).
"""
import pathlib

HTML = (pathlib.Path(__file__).resolve().parent.parent / "roadmap.html").read_text(encoding="utf-8")


def test_show_picker_has_all_requested_completed_with_all_default():
    assert "_rptOpt(f.basis,'all','All items')+_rptOpt(f.basis,'requested','Requested (open)')+_rptOpt(f.basis,'completed','Completed')" in HTML
    assert "var _rptFilters = { from:'', to:'', basis:'all', group:'' };" in HTML
    assert "isDef:function(){ return _rptFilters.basis==='all'; }" in HTML      # old links without rbasis = All


def test_basis_filters_the_set_not_just_the_date_range():
    assert "if(f.basis==='completed' && !termMap[p.status||'']) return false;" in HTML
    assert "if(f.basis==='requested' && (termMap[p.status||''] || parkMap[p.status||''])) return false;" in HTML   # Inactive is not requested


def test_parked_status_is_not_open_or_overdue():
    assert "var parkMap=_val('statusIsParked',{})||{};" in HTML
    assert "open: !termMap[p.status||''] && !parkMap[p.status||'']," in HTML
    assert "!termMap[p.status||''] && !parkMap[p.status||''])," in HTML           # overdue


def test_hide_panels_flips_what_is_shown_even_with_a_filter_active():
    # RPT-PANELS-1: auto-expand (a chip or Space set) used to override the stored choice, so the button did nothing.
    assert "var _panelsCollapsed=(_rptPanelsChoice!==null) ? _rptPanelsChoice : (_rptPanelsCollapsed() && !_rptAutoExpand());" in HTML
    assert "_rptPanelsChoice=!_panelsCollapsed;" in HTML


def test_status_cell_does_not_wrap():
    assert '<td class="frz-rpt-statuscell">' in HTML
    assert ".frz-beta .frz-rpt-table td.frz-rpt-statuscell { white-space:nowrap; }" in HTML


def test_transferred_and_duplicate_are_left_out_of_reports():
    # RPT-RESERVED-1: not opened, not closed - out of every Show option, tile, panel and the CSV.
    assert ("return !p.archived && !p.hidden && p.status!==TRANSFERRED_STATUS && p.status!==DUPLICATE_STATUS; });"
            in HTML)
