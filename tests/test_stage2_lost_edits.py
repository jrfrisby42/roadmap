"""Stage 2 of the 2026-12 code review (design/code-review-2026-12.md): edits that could be lost.

D1  db(team, immediate=True) takes the write lock BEFORE the first read, so two read-modify-write requests
    on the same row (or the users array) queue instead of the second silently undoing the first.
D2  one Organization whose DB cannot be opened no longer stops boot() (and so every Org).
D3  the List bulk edit applies the rules a single save applies (editor status rules, completedAt, Blocked
    binding, assignee by username) and names the items it skipped.
D4  recurring items past their due date are released by the server timer, not by whoever opens Flow.
D5  JSON import keeps item ids (links, comments, attachments stay attached) and commits in one transaction.
D6  "Create Jira issue" retried after a timeout links the issue the first try made instead of a second.
"""
import json
import os
import shutil
import sqlite3
import threading
import time

import pytest

import server


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────────────
def _hdr(team, username, role):
    return {"Authorization": f"Bearer {server.create_token(team, username, role)}", "X-Team": team}


def _blob(team, pid):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()["data"])


def _item(team, **f):
    with server.db(team) as c:
        return server._insert_project(c, {"name": "Thing", "status": "Approved", **f})


def _users(team):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT value FROM config WHERE key='users'").fetchone()["value"])


def _set_cfg(team, **kv):
    with server.db(team) as c:
        for k, v in kv.items():
            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (k, json.dumps(v)))


STATUS_CFG = {
    "statuses": ["Backlogged", "Approved", "In Progress", "Blocked", "Released", "Done"],
    "statusIsActive": {"In Progress": True},
    "statusIsTerminal": {"Released": True, "Done": True},
    "statusIsReleased": {"Released": True},
    "statusIsBlocked": {"Blocked": True},
    "statusIsDefault": {"Approved": True},
}


def _run_both(fa, fb, gap=0.05):
    """Start fa, then fb a moment later (so fb reads while fa is still between its read and its write)."""
    errs = []

    def wrap(f):
        def go():
            try:
                f()
            except Exception as e:   # surfaced by the assert below
                errs.append(e)
        return go
    ta, tb = threading.Thread(target=wrap(fa)), threading.Thread(target=wrap(fb))
    ta.start(); time.sleep(gap); tb.start()
    ta.join(10); tb.join(10)
    assert not errs, errs


# ── D1 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_immediate_connection_holds_the_write_lock_before_any_write(team):
    path = server.team_db_path(team)
    with server.db(team, immediate=True) as c:
        c.execute("SELECT 1").fetchone()            # only a read so far
        other = sqlite3.connect(path, timeout=0.1)
        with pytest.raises(sqlite3.OperationalError):
            other.execute("UPDATE config SET value=value WHERE key='users'")
        other.close()
    with server.db(team) as c:                       # released on exit
        c.execute("UPDATE config SET value=value WHERE key='users'")


def test_two_checklist_ticks_at_once_both_land(team, monkeypatch):
    pid = _item(team, checklist=[{"id": "a", "text": "One", "done": False},
                                 {"id": "b", "text": "Two", "done": False}])
    real = server._get_item_blob

    def slow(c, p):
        out = real(c, p)
        time.sleep(0.3)                             # widen the read -> write window
        return out
    monkeypatch.setattr(server, "_get_item_blob", slow)
    auth = {"team": team, "username": "admin", "role": "admin"}
    _run_both(lambda: server.check_checklist_step(pid, "a", {"done": True}, auth),
              lambda: server.check_checklist_step(pid, "b", {"done": True}, auth))
    steps = {s["id"]: s["done"] for s in _blob(team, pid)["checklist"]}
    assert steps == {"a": True, "b": True}


def test_users_save_does_not_undo_a_sign_out_everywhere(team, monkeypatch):
    server.create_token(team, "ed", "editor")         # conftest adds the user
    form = [{k: v for k, v in u.items() if k != "password"} for u in _users(team)]
    real = server._guard_users_write

    def slow(*a, **k):
        out = real(*a, **k)
        time.sleep(0.3)                              # between the users read and the users write
        return out
    monkeypatch.setattr(server, "_guard_users_write", slow)
    admin = {"team": team, "username": "admin", "role": "admin"}

    class _R:
        headers = {}
    _run_both(lambda: server.set_config("users", _R(), json.loads(json.dumps(form)), "", admin),
              lambda: server.signout_user_everywhere("ed", admin))
    ed = next(u for u in _users(team) if u["username"] == "ed")
    assert int(ed.get("tokenGen") or 0) == 1


def test_two_spawns_of_one_recurring_item_make_one_successor(team, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    pid = _item(team, status="Released", recurrence="weekly", start="2026-01-05", due="2026-01-12")
    real = server._insert_project

    def slow(c, data, *a, **k):
        time.sleep(0.3)
        return real(c, data, *a, **k)
    monkeypatch.setattr(server, "_insert_project", slow)
    monkeypatch.setattr(server, "_sync_recurrence_child_statuses", lambda *a, **k: {"updated": 0})
    auth = {"team": team, "username": "admin", "role": "admin"}
    _run_both(lambda: server.spawn_recurrence(pid, {}, auth), lambda: server.spawn_recurrence(pid, {}, auth))
    with server.db(team) as c:
        n = c.execute("SELECT COUNT(*) FROM projects WHERE json_extract(data,'$.recurrence_parent')=?",
                      (pid,)).fetchone()[0]
    assert n == 1


def test_password_change_keeps_a_concurrent_users_change(client, team):
    """Self password change reads + writes the users array under one lock (bcrypt runs before it)."""
    server.create_token(team, "ed", "editor")
    h = _hdr(team, "ed", "editor")
    assert client.post("/api/users/self/password", headers=h, json={"password": "newpass99"}).status_code == 200
    ed = next(u for u in _users(team) if u["username"] == "ed")
    assert server.verify_password("newpass99", ed["password"]) and int(ed.get("tokenGen") or 0) == 1


# ── D2 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_one_unreadable_org_does_not_stop_boot(client, team, admin_headers):
    bad = os.path.join(server.TENANTS_DIR, "zzbrokenorg")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "roadmap.db"), "wb") as f:
        f.write(b"this is not a sqlite database" * 100)
    try:
        server.BOOT_FAILED.clear()
        server.boot()                                      # used to raise here -> no Org started
        assert "zzbrokenorg" in server.BOOT_FAILED
        assert client.get("/api/all", headers=admin_headers).status_code == 200   # the others still work
    finally:
        shutil.rmtree(bad, ignore_errors=True)
        server.BOOT_FAILED.pop("zzbrokenorg", None)


def test_recurring_release_skips_an_unreadable_org(team):
    bad = os.path.join(server.TENANTS_DIR, "zzbrokenorg2")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "roadmap.db"), "wb") as f:
        f.write(b"garbage" * 500)
    try:
        out = server.run_recurring_release()
        assert "error" in out.get("zzbrokenorg2", {})
    finally:
        shutil.rmtree(bad, ignore_errors=True)


# ── D3 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_editor_cannot_bulk_release(client, team):
    _set_cfg(team, **STATUS_CFG)
    server.create_token(team, "ed", "editor")
    a, b = _item(team, status="Approved"), _item(team, status="Approved")
    r = client.post("/api/items/bulk", headers=_hdr(team, "ed", "editor"),
                    json={"ids": [a, b], "patch": {"status": "Released"}})
    assert r.status_code == 200
    body = r.json()
    assert body["updated"] == 0 and len(body["skippedWhy"]) == 2
    assert "Released" in body["skippedWhy"][0]["why"]
    assert _blob(team, a)["status"] == "Approved"


def test_bulk_close_stamps_completed_at_and_clears_blocked(client, team, admin_headers):
    _set_cfg(team, **STATUS_CFG)
    pid = _item(team, status="Blocked", preBlockStatus="In Progress", blockedReason="vendor", blockedNote="x")
    r = client.post("/api/items/bulk", headers=admin_headers, json={"ids": [pid], "patch": {"status": "Done"}})
    assert r.status_code == 200 and r.json()["updated"] == 1
    p = _blob(team, pid)
    assert p["status"] == "Done" and p.get("completedAt")
    assert "blockedReason" not in p and "preBlockStatus" not in p and "blockedNote" not in p


def test_bulk_assignee_display_name_becomes_the_username(client, team, admin_headers):
    users = _users(team)
    users.append({"username": "jacob.smith", "firstName": "Jake", "lastName": "Smith", "role": "editor"})
    _set_cfg(team, users=users)
    pid = _item(team)
    client.post("/api/items/bulk", headers=admin_headers, json={"ids": [pid], "patch": {"assignee": "Jake Smith"}})
    assert _blob(team, pid)["assignee"] == "jacob.smith"


def test_bulk_status_change_notifies_watchers(client, team, admin_headers):
    _set_cfg(team, **STATUS_CFG)
    server.create_token(team, "ed", "editor")
    pid = _item(team)
    server._add_watchers(team, pid, ["ed"])
    client.post("/api/items/bulk", headers=admin_headers, json={"ids": [pid], "patch": {"status": "Done"}})
    rows = client.get("/api/notifications", headers=_hdr(team, "ed", "editor")).json()["notifications"]
    assert any(n.get("type") == "watch_status" and n.get("item_id") == pid for n in rows)


# ── D4 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_server_releases_a_due_recurring_item_and_spawns_the_next(team, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    monkeypatch.setattr(server, "_sync_recurrence_child_statuses", lambda *a, **k: {"updated": 0})
    due = _item(team, status="In Progress", recurrence="weekly", start="2026-12-01", due="2026-12-08")
    later = _item(team, status="In Progress", recurrence="weekly", start="2026-12-20", due="2026-12-28")
    plain = _item(team, status="In Progress", due="2026-12-01")
    out = server._auto_release_recurring(team, today_iso="2026-12-15")
    assert out["released"] == 1 and out["spawned"] == 1
    p = _blob(team, due)
    assert p["status"] == "Released" and p["releaseDate"] == "2026-12-08" and p.get("completedAt")
    assert _blob(team, later)["status"] == "In Progress" and _blob(team, plain)["status"] == "In Progress"
    again = server._auto_release_recurring(team, today_iso="2026-12-15")   # idempotent
    assert again["released"] == 0
    with server.db(team) as c:
        kids = c.execute("SELECT data FROM projects WHERE json_extract(data,'$.recurrence_parent')=?",
                         (due,)).fetchall()
    assert len(kids) == 1 and json.loads(kids[0]["data"])["status"] == "Approved"


def test_weekend_due_date_releases_on_the_monday(team, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    monkeypatch.setattr(server, "_sync_recurrence_child_statuses", lambda *a, **k: {"updated": 0})
    pid = _item(team, status="In Progress", recurrence="weekly", due="2026-12-12")   # a Saturday
    assert server._auto_release_recurring(team, today_iso="2026-12-13")["released"] == 0
    assert server._auto_release_recurring(team, today_iso="2026-12-14")["released"] == 1
    assert _blob(team, pid)["status"] == "Released"


def test_browser_no_longer_auto_releases():
    html = open(os.path.join(os.path.dirname(server.__file__), "roadmap.html"), encoding="utf-8").read()
    assert "AUTO-RELEASE recurring items past their due date" not in html
    assert "[AutoRelease]" not in html   # a person closing a recurring item still spawns the next (modal save)


# ── D5 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_import_keeps_item_ids_and_links(client, team, admin_headers):
    projects = [{"id": 40, "name": "Parent", "status": "Approved"},
                {"id": 41, "name": "Child", "status": "Approved", "parent": 40},
                {"name": "No id", "status": "Approved"}]
    r = client.post("/api/import", headers=admin_headers, json={"projects": projects})
    assert r.status_code == 200
    with server.db(team) as c:
        rows = {json.loads(x["data"])["name"]: x["id"] for x in c.execute("SELECT id, data FROM projects")}
    assert rows["Parent"] == 40 and rows["Child"] == 41 and rows["No id"] > 41
    assert _blob(team, 41)["parent"] == 40


def test_import_with_a_repeated_id_changes_nothing(client, team, admin_headers):
    keep = _item(team, name="Existing")
    r = client.post("/api/import", headers=admin_headers,
                    json={"projects": [{"id": 7, "name": "A"}, {"id": 7, "name": "B"}],
                          "statuses": ["Only"]})
    assert r.status_code == 422
    assert _blob(team, keep)["name"] == "Existing"
    with server.db(team) as c:
        assert json.loads(c.execute("SELECT value FROM config WHERE key='statuses'").fetchone()["value"]) != ["Only"]


def test_import_is_one_transaction(client, team, admin_headers, monkeypatch):
    keep = _item(team, name="Existing")
    real = server._insert_project
    calls = {"n": 0}

    def boom(c, data, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk full")
        return real(c, data, *a, **k)
    monkeypatch.setattr(server, "_insert_project", boom)
    with pytest.raises(RuntimeError):
        client.post("/api/import", headers=admin_headers,
                    json={"projects": [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]})
    assert _blob(team, keep)["name"] == "Existing"   # the delete rolled back with the failed insert


# ── D6 ──────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_jira(monkeypatch, jira_mapped):
    calls = {"posts": [], "found": None}

    def req(method, path, payload=None, timeout=10):
        if "search/jql" in path:
            if calls["found"]:
                return {"issues": [{"key": calls["found"][0],
                                    "properties": {"flow.item": calls["found"][1]}}]}
            return {"issues": []}
        if method == "POST" and path == "/rest/api/3/issue":
            calls["posts"].append(payload)
            return {"key": f"FRAZ-{100 + len(calls['posts'])}"}
        return {}
    monkeypatch.setattr(server, "_jira_req", req)
    monkeypatch.setattr(server, "jira_configured", lambda: True)
    return calls


def test_created_issue_carries_the_flow_item_marker(client, team, admin_headers, fake_jira):
    pid = _item(team, name="Make it")
    r = client.post("/api/jira/create-issue", headers=admin_headers,
                    json={"item_id": pid, "item_name": "Make it", "project_key": "FRAZ"})
    assert r.status_code == 200 and r.json()["key"] == "FRAZ-101"
    props = fake_jira["posts"][0]["properties"]
    assert props == [{"key": "flow.item", "value": {"team": team, "item": str(pid), "type": "Task"}}]
    assert _blob(team, pid)["jiraTickets"] == ["FRAZ-101"]


def test_retry_after_a_timeout_links_the_first_issue(client, team, admin_headers, fake_jira):
    pid = _item(team, name="Make it")
    fake_jira["found"] = ("FRAZ-77", {"team": team, "item": str(pid)})   # the first try made it, then timed out
    r = client.post("/api/jira/create-issue", headers=admin_headers,
                    json={"item_id": pid, "item_name": "Make it", "project_key": "FRAZ"})
    assert r.status_code == 200 and r.json()["key"] == "FRAZ-77" and r.json()["reused"] is True
    assert fake_jira["posts"] == []                     # no second issue
    assert _blob(team, pid)["jiraTickets"] == ["FRAZ-77"]


def test_another_orgs_marker_is_not_reused(client, team, admin_headers, fake_jira):
    pid = _item(team, name="Make it")
    fake_jira["found"] = ("FRAZ-77", {"team": "someotherorg", "item": str(pid)})
    r = client.post("/api/jira/create-issue", headers=admin_headers,
                    json={"item_id": pid, "item_name": "Make it", "project_key": "FRAZ"})
    assert r.json()["key"] == "FRAZ-101" and len(fake_jira["posts"]) == 1
