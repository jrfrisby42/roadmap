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
