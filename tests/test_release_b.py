"""Release B (code review 2026-12-22): data-safety fixes.

H-3 a client-chosen itemKey on create could block every later create; H-4 importing a Full Backup turned every
item into an empty shell; H-5 a Jira 401 signed people out of Flow; M-2 a resumed transfer trusted the Org stored
on the item; M-3 the operator list matched a username in any Org; M-8 a failed next-cycle spawn ended a recurring
series without a word.
"""
import io
import json
import os
from datetime import date, timedelta
from urllib.error import HTTPError

import pytest

import server


def _hdr(team, user="admin", role="admin"):
    return {"Authorization": f"Bearer {server.create_token(team, user, role)}", "X-Team": team}


def _set_cfg(team, key, val):
    with server.db(team) as c:
        c.execute("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(val)))


def _make_item(team, **fields):
    data = {"name": "Item", "status": "New", "product": ""}
    data.update(fields)
    with server.db(team) as c:
        server._assign_item_key(c, data)
        data["id"] = server._insert_project(c, data)
    return data["id"]


def _get(team, pid):
    with server.db(team) as c:
        return server._get_item_blob(c, pid)


def _all(team):
    with server.db(team) as c:
        return [json.loads(r["data"]) for r in c.execute("SELECT data FROM projects ORDER BY id").fetchall()]


def _fresh_org(slug):
    os.makedirs(os.path.join(server.TENANTS_DIR, slug), exist_ok=True)
    server.init_team_db(slug)
    return slug


# ── H-3: item keys ──────────────────────────────────────────────────────────────
def test_client_cannot_choose_the_key_on_create(client, team, editor_headers):
    r = client.post("/api/projects", json={"name": "x", "itemKey": "FRAZ-3"}, headers=editor_headers)
    assert r.status_code == 200
    assert _get(team, r.json()["id"]).get("itemKey") != "FRAZ-3"


def test_a_key_held_ahead_of_the_counter_does_not_block_creates(client, team, editor_headers):
    # The review's scenario: an item already holds FRAZ-3 (an old import, or a forged create before this fix).
    held = _make_item(team, itemKey="FRAZ-3")
    keys = []
    for i in range(5):
        r = client.post("/api/projects", json={"name": f"n{i}"}, headers=editor_headers)
        assert r.status_code == 200, r.text                     # used to be a 500 from the third create on
        keys.append(_get(team, r.json()["id"])["itemKey"])
    assert "FRAZ-3" not in keys and len(set(keys)) == 5
    assert _get(team, held)["itemKey"] == "FRAZ-3"


# ── H-4: Full Backup files are refused by Import ────────────────────────────────
def test_full_backup_file_is_refused_and_nothing_changes(client, team, admin_headers):
    pid = _make_item(team, name="Keep me")
    backup = client.get("/api/export", headers=admin_headers)
    assert backup.status_code == 200
    data = json.loads(backup.content)
    assert data["projects"] and "data" in data["projects"][0]          # the {id, data} shape
    # what the page used to post (projects straight from the file), and the raw file itself
    for body in ({"projects": data["projects"]}, data):
        r = client.post("/api/import", json=body, headers=admin_headers)
        assert r.status_code == 422 and "Full Backup" in r.json()["detail"]
    assert _get(team, pid)["name"] == "Keep me"                         # nothing was deleted


def test_quick_export_shape_still_imports(client, team, admin_headers):
    _make_item(team, name="Old")
    r = client.post("/api/import", json={"projects": [{"id": 1, "name": "From file", "status": "New"}]},
                    headers=admin_headers)
    assert r.status_code == 200
    assert [p["name"] for p in _all(team)] == ["From file"]


def test_page_refuses_a_full_backup_before_replacing_anything():
    html = open(server.HTML, encoding="utf-8").read()
    i = html.index("RELEASE-B H-4: a Full Backup wraps each item")
    assert html.index("if(!confirm(`Import data from", i) > i                 # the check runs before the confirm


# ── H-5: Jira's 401/403 are not Flow's ──────────────────────────────────────────
@pytest.mark.parametrize("code,want", [(401, 502), (403, 502), (404, 404), (400, 400), (500, 500)])
def test_jira_error_mapping(code, want):
    assert server._jira_upstream_error(code, "x").status_code == want


def test_jira_401_through_the_helper_is_a_502(monkeypatch):
    def refuse(req, timeout=10):
        raise HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"token expired"}'))
    monkeypatch.setattr(server, "urlopen", refuse)
    with pytest.raises(server.HTTPException) as ei:
        server._jira_req("GET", "/rest/api/3/myself")
    assert ei.value.status_code == 502 and "token may have expired" in ei.value.detail


# ── M-2: transfers ──────────────────────────────────────────────────────────────
def _portal_org(slug):
    t = _fresh_org(slug)
    for k, v in (("intakeEnabled", True), ("products", [{"name": "Websites"}]), ("intakeProjects", []),
                 ("statuses", ["New", "Done"]), ("statusIsDefault", {"New": True}),
                 ("statusIsTerminal", {"Done": True}), ("types", ["Bug"]), ("departments", ["Web"])):
        _set_cfg(t, k, v)
    return t


def _pending(target):
    return {"system": server._TRANSFER_SYSTEM, "kind": "transferred-to", "status": "pending",
            "operationRef": "f" * 32, "targetTeam": target, "targetProject": "", "at": "2026-12-01T00:00:00Z"}


def test_resume_rechecks_the_recorded_target(client, team):
    closed = _fresh_org("rbclosed")                                    # a real Org whose portal is OFF
    open_t = _portal_org("rbopen")
    pid = _make_item(team, externalRefs=[_pending(closed)])
    r = client.post(f"/api/items/{pid}/transfer", json={"targetTeam": open_t, "targetProject": "Websites"},
                    headers=_hdr(team))
    assert r.status_code == 200 and r.json()["targetTeam"] == open_t   # went where it was asked, not to the marker
    assert _all(closed) == []


def test_resume_to_a_valid_target_still_resumes(client, team):
    tgt = _portal_org("rbresume")
    pid = _make_item(team, externalRefs=[_pending(tgt)])
    r = client.post(f"/api/items/{pid}/transfer", json={"targetTeam": tgt, "targetProject": "Websites"},
                    headers=_hdr(team))
    assert r.status_code == 200 and r.json()["operationRef"] == "f" * 32


def test_import_drops_pending_transfer_markers_but_keeps_links(client, team, admin_headers):
    linked = {"system": server._TRANSFER_SYSTEM, "kind": "transferred-to", "status": "linked",
              "targetTeam": "x", "targetId": 1}
    asset = {"system": "assethub", "id": "a1"}
    r = client.post("/api/import", json={"projects": [{"id": 1, "name": "i", "status": "New",
                                                       "externalRefs": [_pending("x"), linked, asset]}]},
                    headers=admin_headers)
    assert r.status_code == 200
    refs = _get(team, 1)["externalRefs"]
    assert linked in refs and asset in refs and not any(x.get("status") == "pending" for x in refs)


# ── M-3: the operator list names Org:username ───────────────────────────────────
def test_bare_username_entry_matches_nobody(client, team, monkeypatch):
    monkeypatch.setattr(server, "SYS_STATUS_USERS", frozenset({"admin"}))
    assert client.get("/api/system/status", headers=_hdr(team)).status_code == 403


def test_same_username_in_another_org_is_refused(client, team, monkeypatch):
    other = _fresh_org(team + "z")
    monkeypatch.setattr(server, "SYS_STATUS_USERS", frozenset({f"{team}:admin"}))
    assert client.get("/api/system/status", headers=_hdr(team)).status_code == 200
    assert client.get("/api/system/status", headers=_hdr(other)).status_code == 403
    assert client.get("/api/all", headers=_hdr(other)).json()["sysStatusVisible"] is False


def test_companies_view_needs_the_admin_role(client, team, monkeypatch):
    # Listed in both forms, so only the role can refuse it (the old code let any listed role in).
    monkeypatch.setattr(server, "SYS_STATUS_USERS", frozenset({f"{team}:watcher", "watcher"}))
    assert client.get("/api/sys/companies", headers=_hdr(team, "watcher", "viewer")).status_code == 403


# ── M-8: a missing next cycle is created on a later run ─────────────────────────
def _recur_cfg(team):
    for k, v in (("statuses", ["New", "In Progress", "Released"]), ("statusIsDefault", {"New": True}),
                 ("statusIsReleased", {"Released": True}), ("statusIsTerminal", {"Released": True}),
                 ("statusIsActive", {"In Progress": True})):
        _set_cfg(team, k, v)


def _finished_recurring(team, days_ago):
    d = (date.today() - timedelta(days=days_ago)).isoformat()
    return _make_item(team, name="Weekly check", status="Released", recurrence="weekly",
                      start=d, due=d, releaseDate=d, completedAt=d + "T12:00:00+00:00")


def _children(team, pid):
    return [p for p in _all(team) if p.get("recurrence_parent") == pid]


def test_recent_finish_without_next_cycle_gets_one(team):
    _recur_cfg(team)
    pid = _finished_recurring(team, 3)
    out = server._auto_release_recurring(team)
    assert out["respawned"] == 1 and len(_children(team, pid)) == 1
    assert server._auto_release_recurring(team)["respawned"] == 0        # once only
    assert len(_children(team, pid)) == 1


def test_old_finish_without_next_cycle_is_left_alone(team):
    # A series someone ended by deleting its next cycle must stay ended.
    _recur_cfg(team)
    pid = _finished_recurring(team, 30)
    assert server._auto_release_recurring(team)["respawned"] == 0
    assert _children(team, pid) == []


def test_finish_with_a_next_cycle_is_left_alone(team):
    _recur_cfg(team)
    pid = _finished_recurring(team, 2)
    _make_item(team, name="Weekly check", status="New", recurrence="weekly", recurrence_parent=pid)
    assert server._auto_release_recurring(team)["respawned"] == 0
    assert len(_children(team, pid)) == 1


def test_due_recurring_item_is_still_released_and_spawned(team):
    _recur_cfg(team)
    d = (date.today() - timedelta(days=2)).isoformat()
    pid = _make_item(team, name="Due", status="In Progress", recurrence="weekly", start=d, due=d)
    out = server._auto_release_recurring(team)
    assert out["released"] == 1 and out["spawned"] == 1 and out["respawned"] == 0
    assert _get(team, pid)["status"] == "Released" and len(_children(team, pid)) == 1
