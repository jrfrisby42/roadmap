"""Release E (second-pass review 2026-12-22, CODE_REVIEW_PASS2_2026-12-22.md).

N-1 a comment's item id reached the audit page raw; N-4 routes that write a list themselves hand back its version;
N-5 a deleted next cycle of a recurring item was recreated; N-14 the recurring pass locks only what may change;
N-7 import skipped the item checks; N-8 transfer skipped the receiving portal's rules; N-9 (J.R.) the Team follows
a new assignee only when it tracked the old one; N-13 a Jira sync pass that changed nothing writes nothing; plus
M-13 open redirect, L-8 editors creating Released items, N-10 roles + CSP reports, N-6 unchanged Jira mapping.
(N-2 and N-3 are page code: checked with the page harness, not here.)
"""
import json
import os
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

import server


def _hdr(team, user="admin", role="admin", **extra):
    return {"Authorization": f"Bearer {server.create_token(team, user, role)}", "X-Team": team, **extra}


def _set_cfg(team, key, val):
    with server.db(team) as c:
        c.execute("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(val)))


def _cfg(team, key):
    with server.db(team) as c:
        row = c.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def _make(team, **fields):
    data = {"name": "Item", "status": "Planned", **fields}
    with server.db(team) as c:
        server._assign_item_key(c, data)
        data["id"] = server._insert_project(c, data)
    return data["id"]


def _blob(team, pid):
    with server.db(team) as c:
        return server._get_item_blob(c, pid)


def _all(team):
    with server.db(team) as c:
        return [{**json.loads(r["data"]), "id": r["id"]} for r in c.execute("SELECT id, data FROM projects")]


# ── N-1 ───────────────────────────────────────────────────────────────────────────────────────────────
def test_a_comment_needs_a_real_item_id(client, team):
    pid = _make(team)
    h = _hdr(team, "vic", "viewer")
    assert client.post("/api/comments", json={"item_id": "<img src=x onerror=alert(1)>", "body": "x"},
                       headers=h).status_code == 422
    assert client.post("/api/comments", json={"item_id": 999999, "body": "x"}, headers=h).status_code == 404
    assert client.post("/api/comments", json={}, headers=h).status_code == 422          # was a 500
    assert client.post("/api/comments", json={"item_id": str(pid), "body": "ok"}, headers=h).status_code == 200


def test_the_audit_page_escapes_the_item_id(team):
    with server.db(team) as c:
        c.execute("INSERT INTO audit_log(ts,username,action,project_id,project_name) VALUES(?,?,?,?,?)",
                  ("2026-12-23 00:00:00 UTC", "vic", "comment:edit", "<img src=x onerror=alert(1)>", "n"))
    tc = TestClient(server.app)
    tc.cookies.set("frazil_session", server.create_token(team, "admin", "admin"))
    r = tc.get(f"/audit?team={team}")
    assert r.status_code == 200
    assert "<img src=x" not in r.text and "&lt;img src=x" in r.text


# ── N-4 ───────────────────────────────────────────────────────────────────────────────────────────────
def test_seeding_reasons_hands_back_the_new_version(client, team):
    r = client.post("/api/admin/seed-reasons", json={}, headers=_hdr(team))
    assert r.status_code == 200
    v = r.json()["configVersions"]["changeReasons"]
    assert v == server._cfg_current_ver(team, "changeReasons")
    assert client.put("/api/config/changeReasons", json=_cfg(team, "changeReasons") + ["Other"],
                      headers=_hdr(team, **{"X-Config-Base": v})).status_code == 200


# ── N-5 / N-14 ────────────────────────────────────────────────────────────────────────────────────────
def _recur_cfg(team):
    for k, v in (("statuses", ["New", "In Progress", "Released"]), ("statusIsDefault", {"New": True}),
                 ("statusIsReleased", {"Released": True}), ("statusIsTerminal", {"Released": True}),
                 ("statusIsActive", {"In Progress": True})):
        _set_cfg(team, k, v)


def _finished_recurring(team, days_ago=3):
    d = (date.today() - timedelta(days=days_ago)).isoformat()
    return _make(team, name="Weekly check", status="Released", recurrence="weekly",
                 start=d, due=d, releaseDate=d, completedAt=d + "T12:00:00+00:00")


def _kids(team, pid):
    return [p for p in _all(team) if p.get("recurrence_parent") == pid]


def test_a_deleted_next_cycle_is_not_recreated(client, team):
    _recur_cfg(team)
    pid = _finished_recurring(team)
    assert server._auto_release_recurring(team)["respawned"] == 1
    kid = _kids(team, pid)[0]["id"]
    assert _blob(team, pid)["recurNext"] == kid
    assert client.delete(f"/api/projects/{kid}", headers=_hdr(team)).status_code in (200, 204)
    for _ in range(3):
        assert server._auto_release_recurring(team)["respawned"] == 0
    assert _kids(team, pid) == []


def test_an_existing_next_cycle_gets_the_mark(team):
    _recur_cfg(team)
    pid = _finished_recurring(team)
    kid = _make(team, name="Weekly check", status="New", recurrence="weekly", recurrence_parent=pid)
    assert server._auto_release_recurring(team)["respawned"] == 0
    assert _blob(team, pid)["recurNext"] == kid


def test_recur_next_is_server_owned_and_not_inherited(client, team):
    _recur_cfg(team)
    r = client.post("/api/projects", json={"name": "x", "status": "New", "recurNext": 5}, headers=_hdr(team))
    assert r.status_code == 200 and "recurNext" not in _blob(team, r.json()["id"])
    assert "recurNext" in server.SERVER_OWNED_FIELDS and "recurNext" in server.RECURRENCE_SKIP_KEYS


def test_the_pass_only_looks_at_items_that_may_change(team):
    term = {"Released": True}
    today = date.today()
    old = (today - timedelta(days=40)).isoformat()
    assert not server._recur_needs_look({"recurrence": "weekly", "status": "Released", "releaseDate": old}, term, today)
    assert not server._recur_needs_look({"recurrence": "weekly", "status": "Released", "recurNext": 3,
                                         "releaseDate": today.isoformat()}, term, today)
    assert server._recur_needs_look({"recurrence": "weekly", "status": "Released",
                                     "releaseDate": today.isoformat()}, term, today)
    assert not server._recur_needs_look({"recurrence": "weekly", "status": "New",
                                         "due": (today + timedelta(days=5)).isoformat()}, term, today)
    assert server._recur_needs_look({"recurrence": "weekly", "status": "New",
                                     "due": (today - timedelta(days=5)).isoformat()}, term, today)


# ── N-7 ───────────────────────────────────────────────────────────────────────────────────────────────
def _import(client, team, items, **extra):
    return client.post("/api/import", json={"projects": items, **extra}, headers=_hdr(team))


def test_import_refuses_bad_values_before_deleting_anything(client, team):
    keep = _make(team, name="Keep me")
    for bad in ({"id": 1, "name": "A", "status": "<img src=x onerror=1>"},
                {"id": 1, "name": "A", "priority": {"x": 1}},
                {"id": 1, "name": "A", "storyPoints": "<b>3</b>"},
                {"id": 1, "name": "A", "jiraTickets": "FRAZ-1"},
                {"id": 1, "name": "A", "source": "portal", "reporterEmail": "not an address"}):
        r = _import(client, team, [bad])
        assert r.status_code == 422, (bad, r.text)
        assert "nothing was imported" in r.json()["detail"]
    assert [p["id"] for p in _all(team)] == [keep]


def test_import_keeps_a_restore_but_cleans_what_points_outside(client, team):
    items = [{"id": 7, "name": "Ticket", "status": "Gone status", "source": "portal",
              "reporter": "Jane", "reporterEmail": "jane@example.com", "createdAt": "2025-01-01T00:00:00+00:00",
              "links": [{"id": 8, "type": "relates"}],
              "extLinks": [{"url": "javascript:alert(1)", "label": "x"}, {"url": "https://ok.example/a", "label": "ok"}],
              "ccList": [{"id": "a", "email": "bad address"}, {"id": "b", "email": "cc@example.com"}],
              "attachments": [{"id": "abc", "key": "items/99/abc/f.png", "name": "f.png"},
                              {"id": "def", "key": "items/7/def/g.png", "name": "g.png"}]},
             {"id": 8, "name": "Other"}]
    r = _import(client, team, items)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["attachmentsDropped"] == 1 and out["linksDropped"] == 1 and out["ccDropped"] == 1
    p = _blob(team, 7)
    assert p["status"] == "Gone status" and p["reporterEmail"] == "jane@example.com" and p["source"] == "portal"
    assert p["links"] == [{"id": 8, "type": "relates"}]                 # item-to-item links are not URLs
    assert [l["url"] for l in p["extLinks"]] == ["https://ok.example/a"]
    assert [c["email"] for c in p["ccList"]] == ["cc@example.com"]
    assert [a["id"] for a in p["attachments"]] == ["def"]


# ── N-8 ───────────────────────────────────────────────────────────────────────────────────────────────
def _target(name, domains):
    os.makedirs(os.path.join(server.TENANTS_DIR, name), exist_ok=True)
    server.init_team_db(name)
    for k, v in (("intakeEnabled", True), ("products", [{"name": "Websites"}]), ("intakeProjects", []),
                 ("statuses", ["New", "Done"]), ("statusIsDefault", {"New": True}),
                 ("statusIsTerminal", {"Done": True}), ("intakeDomains", domains)):
        _set_cfg(name, k, v)
    return name


def test_transfer_applies_the_receiving_portals_rules(client, team):
    tgt = _target("tgtrele", ["good.example"])
    bad = _make(team, name="T", reporter="Eve", reporterEmail="eve@evil.example", source="portal")
    r = client.post(f"/api/items/{bad}/transfer", json={"targetTeam": tgt, "targetProject": "Websites"},
                    headers=_hdr(team))
    assert r.status_code == 422 and "portal" in r.json()["detail"]
    assert _all(tgt) == []                                              # nothing arrived
    ok = _make(team, name="T2", reporter="Ann", reporterEmail="ann@good.example", source="portal",
               ccList=[{"id": "1", "email": "boss@good.example"}, {"id": "2", "email": "x@evil.example"}])
    r = client.post(f"/api/items/{ok}/transfer", json={"targetTeam": tgt, "targetProject": "Websites"},
                    headers=_hdr(team))
    assert r.status_code == 200, r.text
    got = _blob(tgt, r.json()["targetId"])
    assert [c["email"] for c in got["ccList"]] == ["boss@good.example"]
    with server.db(tgt) as c:   # the history row went in with the copy
        assert c.execute("SELECT COUNT(*) n FROM activities WHERE item_id=?", (r.json()["targetId"],)).fetchone()["n"] == 1


def test_transfer_refuses_a_name_that_is_not_text(client, team):
    tgt = _target("tgtrele2", [])
    pid = _make(team, name="T")
    with server.db(team) as c:
        p = server._get_item_blob(c, pid); p["name"] = {"x": 1}
        c.execute("UPDATE projects SET data=? WHERE id=?", (json.dumps(p), pid))
    r = client.post(f"/api/items/{pid}/transfer", json={"targetTeam": tgt, "targetProject": "Websites"},
                    headers=_hdr(team))
    assert r.status_code == 422 and _all(tgt) == []


# ── N-9 (J.R.) ────────────────────────────────────────────────────────────────────────────────────────
USERS = [{"username": "admin", "role": "admin", "builtin": True},
         {"username": "sam", "role": "editor", "ownerFilter": "Support"},
         {"username": "dev1", "role": "editor", "ownerFilter": "Engineering"},
         {"username": "dev2", "role": "editor", "ownerFilter": "Platform"}]


def test_a_team_set_on_purpose_stays_when_the_assignee_changes(client, team):
    assert client.put("/api/config/users", json=USERS, headers=_hdr(team)).status_code == 200
    r = client.post("/api/projects", json={"name": "Ticket", "status": "Planned", "assignee": "sam"}, headers=_hdr(team))
    pid = r.json()["id"]
    assert r.json()["dev"] == "Support"                                   # tracking sam
    r = client.put(f"/api/projects/{pid}", json={"assignee": "dev1"}, headers=_hdr(team))
    assert r.json()["dev"] == "Engineering"                               # followed: it tracked the old assignee
    r = client.put(f"/api/projects/{pid}", json={"dev": "Support"}, headers=_hdr(team))    # set on purpose
    r = client.put(f"/api/projects/{pid}", json={"assignee": "dev2"}, headers=_hdr(team))
    assert r.json()["dev"] == "Support"                                   # stays


# ── N-13 ──────────────────────────────────────────────────────────────────────────────────────────────
def test_a_sync_pass_that_changed_nothing_writes_nothing():
    now = datetime.now(timezone.utc)
    fresh = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")
    stale = (now - timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S UTC")
    base = {"name": "x", "jiraCache": {"FRAZ-1": {"status": "Open"}}}
    stored = json.dumps({**base, "jiraLastSync": fresh})
    assert not server._jira_sync_write_needed(stored, {**base, "jiraLastSync": "now"})
    assert server._jira_sync_write_needed(stored, {**base, "jiraCache": {"FRAZ-1": {"status": "Done"}}, "jiraLastSync": "now"})
    assert server._jira_sync_write_needed(json.dumps({**base, "jiraLastSync": stale}), {**base, "jiraLastSync": "now"})
    # each cached issue's own syncedAt changes on every fetch and must not count as a change (6.62.95)
    a = {"name": "x", "jiraCache": {"FRAZ-1": {"status": "Open", "syncedAt": "2026-12-23 18:32:00 UTC"}}, "jiraLastSync": fresh}
    b = {"name": "x", "jiraCache": {"FRAZ-1": {"status": "Open", "syncedAt": "2026-12-23 18:47:00 UTC"}}, "jiraLastSync": "now"}
    assert not server._jira_sync_write_needed(json.dumps(a), b)


# ── small items ───────────────────────────────────────────────────────────────────────────────────────
def test_beta_redirect_stays_on_this_site(client):
    r = client.get("/beta//evil.example/x", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/evil.example/x"


def test_an_editor_cannot_create_a_released_item(client, team, allow_statuses):
    allow_statuses(team, "Released")
    _set_cfg(team, "statusIsReleased", {"Released": True})
    r = client.post("/api/projects", json={"name": "x", "status": "Released"}, headers=_hdr(team, "ed", "editor"))
    assert r.status_code == 403
    assert client.post("/api/projects", json={"name": "x", "status": "Released"}, headers=_hdr(team)).status_code == 200


def test_non_numeric_weeks_is_a_422_not_a_500(client, team):
    pid = _make(team)
    assert client.put(f"/api/projects/{pid}", json={"dueWeeks": "lots"}, headers=_hdr(team)).status_code == 422


def test_users_save_refuses_unknown_roles_and_odd_usernames(client, team):
    users = _cfg(team, "users")
    for bad in ({"username": "eve", "role": "Viewer"}, {"username": "<b>eve</b>", "role": "viewer"},
                {"username": "", "role": "viewer"}):
        assert client.put("/api/config/users", json=users + [bad], headers=_hdr(team)).status_code == 422


def test_an_unknown_stored_role_signs_the_person_out(client, team):
    users = _cfg(team, "users") + [{"username": "eve", "role": "editor"}]
    _set_cfg(team, "users", users)
    h = _hdr(team, "eve", "editor")
    assert client.get("/api/all", headers=h).status_code == 200
    _set_cfg(team, "users", [dict(u, role="Viewer") if u["username"] == "eve" else u for u in users])
    assert client.get("/api/all", headers=h).status_code == 401


def test_csp_reports_ignore_junk_and_strip_line_breaks(client, caplog, monkeypatch):
    monkeypatch.setattr(server, "_CSP_SEEN", {})
    monkeypatch.setattr(server, "_rate", {})
    client.post("/api/csp-report", content=json.dumps({"csp-report": {"effective-directive": "junk-" + "x" * 10,
                                                                      "blocked-uri": "https://a.example/"}}))
    client.post("/api/csp-report", content=json.dumps({"csp-report": {"effective-directive": "img-src",
                                                                      "blocked-uri": "https://b.example/\nFAKE LINE"}}))
    assert len(server._CSP_SEEN) == 1
    (d, blocked), = server._CSP_SEEN.keys()
    assert d == "img-src" and "\n" not in blocked
    for _ in range(15):
        client.post("/api/csp-report", content=json.dumps({"csp-report": {"effective-directive": "img-src",
                                                                          "blocked-uri": f"https://c{_}.example/"}}))
    assert len(server._CSP_SEEN) < 12                                     # rate-limited per address


def test_an_unchanged_jira_mapping_is_not_refused(client, team, monkeypatch):
    _set_cfg(team, "jiraProjectMapping", {"Web": "OLD"})
    monkeypatch.setattr(server, "JIRA_ORG_PROJECTS", {team: {"FRAZ"}})
    assert client.put("/api/config/jiraProjectMapping", json={"Web": "OLD", "App": "FRAZ"},
                      headers=_hdr(team)).status_code == 200
    assert client.put("/api/config/jiraProjectMapping", json={"Web": "NEW"}, headers=_hdr(team)).status_code == 422
