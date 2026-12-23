"""Release F (second-pass review leftovers + J.R. 2026-12-23).

ASSET-LINK-SEND an asset linked to an already-finished item gets its service event; N-11 renaming a status or
Space renames it everywhere; M-11 the Jira description push asks before overwriting an edit made in Jira; M-15
primary-admin gaps; M-18 a re-created username does not revive old tokens; M-17 /ticket opens only tickets and
hides staff uploads; M-14 security headers; M-9 timer runs report failure; N-16 busy database = 503 + Retry-After.
"""
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

import server
from tests.test_service_events import (UUID1, UUID2, _enable, _install, _link, _seed_user, _stored)


def _hdr(team, user="admin", role="admin"):
    return {"Authorization": f"Bearer {server.create_token(team, user, role)}", "X-Team": team}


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


# ── ASSET-LINK-SEND ───────────────────────────────────────────────────────────────────────────────────────
def test_linking_an_asset_to_a_finished_item_sends_its_event(client, team, monkeypatch):
    _enable(team, monkeypatch)
    state = _install(monkeypatch)
    _seed_user(team)
    pid = client.post("/api/projects", json={"name": "Laptop", "status": "Planned", "assignee": "dev1"},
                      headers=_hdr(team)).json()["id"]
    assert _link(client, _hdr(team), pid, UUID1).status_code == 200
    assert client.put(f"/api/projects/{pid}", json={"status": "Released"}, headers=_hdr(team)).status_code == 200
    assert len(state["posts"]) == 1                                           # the close sent UUID1
    first = _stored(team, pid)["assetServiceSync"][UUID1]
    assert _link(client, _hdr(team), pid, UUID2).status_code == 200         # linked after closing
    assert len(state["posts"]) == 2 and state["posts"][-1]["path"].endswith(UUID2 + "/service-events")
    body = state["posts"][-1]["body"]
    assert body["source_reference"] == str(pid) and body["occurred_at"] == _stored(team, pid)["completedAt"]
    sync = _stored(team, pid)["assetServiceSync"]
    assert sync[UUID2]["state"] == "sent" and sync[UUID1] == first           # UUID1's record untouched


def test_linking_to_an_open_item_sends_nothing(client, team, monkeypatch):
    _enable(team, monkeypatch)
    state = _install(monkeypatch)
    pid = client.post("/api/projects", json={"name": "Laptop", "status": "Planned"}, headers=_hdr(team)).json()["id"]
    assert _link(client, _hdr(team), pid, UUID1).status_code == 200
    assert state["posts"] == []


# ── N-11 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_renaming_a_status_renames_it_everywhere(client, team):
    _set_cfg(team, "statusIsActive", {"In Progress": True})
    _set_cfg(team, "statusIgnoreConflicts", {"In Progress": False})
    _set_cfg(team, "jiraStatusMapping", {"In Progress": "In Dev"})
    _set_cfg(team, "jiraPullStatusMap", {"Code Review": "In Progress"})
    _set_cfg(team, "boards", [{"id": "b1", "name": "B", "columns": [
        {"name": "Doing", "statuses": ["In Progress"], "dropStatus": "In Progress"}]}])
    pid = _make(team, status="In Progress")
    other = _make(team, status="Planned")
    with server.db(team) as c:
        ts_before = c.execute("SELECT updated_ts FROM projects WHERE id=?", (pid,)).fetchone()[0]
        since_before = c.execute("SELECT since FROM status_since WHERE pid=?", (pid,)).fetchone()[0]
    time.sleep(1.1)
    r = client.post("/api/admin/rename", json={"kind": "status", "from": "In Progress", "to": "Working"},
                    headers=_hdr(team))
    assert r.status_code == 200, r.text
    assert r.json()["items"] == 1 and "statuses" in r.json()["configVersions"]
    assert "Working" in _cfg(team, "statuses") and "In Progress" not in _cfg(team, "statuses")
    assert _cfg(team, "statusIsActive") == {"Working": True}
    assert _cfg(team, "statusIgnoreConflicts") == {"Working": False}
    assert _cfg(team, "jiraStatusMapping") == {"Working": "In Dev"}
    assert _cfg(team, "jiraPullStatusMap") == {"Code Review": "Working"}
    col = _cfg(team, "boards")[0]["columns"][0]
    assert col["statuses"] == ["Working"] and col["dropStatus"] == "Working"
    assert _blob(team, pid)["status"] == "Working" and _blob(team, other)["status"] == "Planned"
    with server.db(team) as c:
        row = c.execute("SELECT status, updated_ts FROM projects WHERE id=?", (pid,)).fetchone()
        since = c.execute("SELECT status, since FROM status_since WHERE pid=?", (pid,)).fetchone()
    assert row["status"] == "Working" and row["updated_ts"] == ts_before        # indexed column; no 409 for open modals
    assert since["status"] == "Working" and since["since"] == since_before     # time in status kept
    # the item still saves with the new name; the old name is gone
    assert client.put(f"/api/projects/{pid}", json={"status": "Working"}, headers=_hdr(team)).status_code == 200


def test_renaming_a_space_renames_it_everywhere(client, team):
    _set_cfg(team, "products", [{"name": "Web", "keyPrefix": "WEB"}, {"name": "App"}])
    _set_cfg(team, "jiraProjectMapping", {"Web": "FRAZ"})
    _set_cfg(team, "intakeProjects", ["Web"])
    _set_cfg(team, "intakeProjectEmails", {"Web": "web@example.com"})
    pid = _make(team, product="Web")
    r = client.post("/api/admin/rename", json={"kind": "space", "from": "Web", "to": "Websites"}, headers=_hdr(team))
    assert r.status_code == 200, r.text
    assert [p["name"] for p in _cfg(team, "products")] == ["Websites", "App"]
    assert _cfg(team, "products")[0]["keyPrefix"] == "WEB"
    assert _cfg(team, "jiraProjectMapping") == {"Websites": "FRAZ"}
    assert _cfg(team, "intakeProjects") == ["Websites"]
    assert _cfg(team, "intakeProjectEmails") == {"Websites": "web@example.com"}
    assert _blob(team, pid)["product"] == "Websites"


def test_rename_refusals(client, team):
    _set_cfg(team, "products", [{"name": "Web"}, {"name": "App"}])
    h = _hdr(team)
    assert client.post("/api/admin/rename", json={"kind": "space", "from": "Web", "to": "App"}, headers=h).status_code == 409
    assert client.post("/api/admin/rename", json={"kind": "space", "from": "Nope", "to": "X"}, headers=h).status_code == 404
    assert client.post("/api/admin/rename", json={"kind": "status", "from": "Planned", "to": "<b>x</b>"}, headers=h).status_code == 422
    assert client.post("/api/admin/rename", json={"kind": "type", "from": "a", "to": "b"}, headers=h).status_code == 422
    assert client.post("/api/admin/rename", json={"kind": "space", "from": "Web", "to": "W2"},
                       headers=_hdr(team, "ed", "editor")).status_code == 403
    v = server._cfg_current_ver(team, "products")
    _set_cfg(team, "products", [{"name": "Web"}, {"name": "App"}, {"name": "New"}])     # someone else saved
    r = client.post("/api/admin/rename", json={"kind": "space", "from": "Web", "to": "W2"},
                    headers={**h, "X-Config-Base": v})
    assert r.status_code == 409


# ── M-11 ──────────────────────────────────────────────────────────────────────────────────────────────────
def _adf(text):
    return {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


@pytest.fixture
def fake_jira(monkeypatch, team):
    monkeypatch.setattr(server, "jira_configured", lambda: True)
    _set_cfg(team, "jiraProjectMapping", {"Web": "FRAZ"})
    st = {"desc": _adf("original"), "puts": 0}

    def req(method, path, payload=None, timeout=10):
        if method == "GET":
            return {"fields": {"description": st["desc"]}}
        if method == "PUT":
            st["puts"] += 1
            if "description" not in payload["fields"]:
                return {}
            d = payload["fields"]["description"]
            # Jira re-serialises what it is sent (adds attrs); the words stay the same
            st["desc"] = {**d, "content": [{**p, "attrs": {"localId": "x"}} for p in d["content"]]}
            return {}
        return {}
    monkeypatch.setattr(server, "_jira_req", req)
    return st


def test_the_push_asks_before_overwriting_a_jira_edit(client, team, fake_jira):
    h = _hdr(team)
    put = lambda text, **kw: client.put("/api/jira/issue/FRAZ-1", headers=h,
                                        json={"fields": {"description": _adf(text)}, "flowReplace": True, **kw})
    assert put("from flow 1").status_code == 200          # first push: nothing recorded yet, goes through
    assert put("from flow 2").status_code == 200          # Jira holds what Flow sent (re-serialised): no question
    fake_jira["desc"] = _adf("someone typed this in Jira")
    r = put("from flow 3")
    assert r.status_code == 409 and "changed in Jira" in r.json()["detail"]
    assert fake_jira["desc"] == _adf("someone typed this in Jira")      # not overwritten
    assert put("from flow 3", force=True).status_code == 200            # the person said replace
    assert fake_jira["puts"] == 3


def test_other_jira_field_updates_are_not_checked(client, team, fake_jira):
    fake_jira["desc"] = _adf("edited in Jira")
    with server.db(team) as c:
        c.execute("INSERT INTO jira_desc_state(ticket,hash,at) VALUES('FRAZ-1','old','x')")
    r = client.put("/api/jira/issue/FRAZ-1", headers=_hdr(team), json={"fields": {"summary": "x"}})
    assert r.status_code == 200


# ── M-15 ──────────────────────────────────────────────────────────────────────────────────────────────────
ADMINS = [{"username": "admin", "role": "admin", "builtin": True},
          {"username": "boss2", "role": "admin"}, {"username": "boss3", "role": "admin"}]


def test_a_non_primary_admin_cannot_revoke_another_admin(client, team):
    _set_cfg(team, "users", ADMINS)
    users = [dict(u, revokedAt="2026-12-23T00:00:00Z") if u["username"] == "boss3" else u for u in ADMINS]
    r = client.put("/api/config/users", json=users, headers=_hdr(team, "boss2", "admin"))
    assert r.status_code == 403
    assert client.put("/api/config/users", json=users, headers=_hdr(team)).status_code == 200   # the primary can


def test_a_non_primary_admin_cannot_unlink_another_admin(client, team):
    _set_cfg(team, "users", [dict(u, entraOid="oid-" + u["username"]) for u in ADMINS])
    assert client.post("/api/users/admin/sso-unlink", headers=_hdr(team, "boss2", "admin")).status_code == 403
    assert client.post("/api/users/boss3/sso-unlink", headers=_hdr(team, "boss2", "admin")).status_code == 403
    assert client.post("/api/users/boss3/sso-unlink", headers=_hdr(team)).status_code == 200


# ── M-18 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_recreated_username_does_not_revive_old_tokens(client, team):
    base = [{"username": "admin", "role": "admin", "builtin": True}]
    assert client.put("/api/config/users", json=base + [{"username": "sam", "role": "viewer"}],
                      headers=_hdr(team)).status_code == 200
    old = _hdr(team, "sam", "viewer")
    assert client.get("/api/all", headers=old).status_code == 200
    time.sleep(1.1)
    assert client.put("/api/config/users", json=base, headers=_hdr(team)).status_code == 200            # deleted
    assert client.put("/api/config/users", json=base + [{"username": "sam", "role": "admin"}],
                      headers=_hdr(team)).status_code == 200                                              # back, as admin
    assert client.get("/api/all", headers=old).status_code == 401
    assert client.get("/api/export", headers=old).status_code == 401
    assert client.get("/api/all", headers=_hdr(team, "sam", "admin")).status_code == 200                 # a new sign-in works


def test_token_since_is_server_owned(client, team):
    base = [{"username": "admin", "role": "admin", "builtin": True}]
    client.put("/api/config/users", json=base + [{"username": "sam", "role": "viewer"}], headers=_hdr(team))
    since = next(u for u in _cfg(team, "users") if u["username"] == "sam")["tokenSince"]
    client.put("/api/config/users", json=base + [{"username": "sam", "role": "viewer", "tokenSince": 1}],
               headers=_hdr(team))
    assert next(u for u in _cfg(team, "users") if u["username"] == "sam")["tokenSince"] == since


# ── M-17 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_ticket_page_opens_only_tickets_and_hides_staff_uploads(client, team):
    _set_cfg(team, "users", [{"username": "admin", "role": "admin", "builtin": True}, {"username": "tech", "role": "editor"}])
    staff_item = _make(team, name="Internal work")
    r = client.get(f"/ticket?team={team}&id={staff_item}&t={server._ticket_token(team, str(staff_item))}")
    assert r.status_code == 404
    tk = _make(team, name="Printer broken", source="portal", reporter="Ann", reporterEmail="ann@example.com",
               attachments=[{"id": "a", "name": "photo-of-printer.png", "by": "ann@example.com"},
                            {"id": "b", "name": "internal-notes.pdf", "by": "tech"}])
    r = client.get(f"/ticket?team={team}&id={tk}&t={server._ticket_token(team, str(tk))}")
    assert r.status_code == 200
    assert "photo-of-printer.png" in r.text and "internal-notes.pdf" not in r.text
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"


# ── M-14 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_security_headers_on_every_page(client):
    for path in ("/", "/report", "/api/version"):
        r = client.get(path)
        assert r.headers.get("x-content-type-options") == "nosniff", path
        assert r.headers.get("x-frame-options") == "SAMEORIGIN", path
        assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin", path
        assert "max-age" in r.headers.get("strict-transport-security", ""), path
    r = client.get("/?pwtoken=abc")
    assert r.headers.get("cache-control") == "no-store" and r.headers.get("referrer-policy") == "no-referrer"


# ── M-9 ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_failed_step_makes_the_run_fail():
    assert server._run_failed({"development": {"linked": {"synced": 3, "errors": 2}}}) is False
    assert server._run_failed({"development": {"pullError": "HTTP 503"}}) is True
    assert server._run_failed({"it": {"error": "database disk image is malformed"}}) is True
    assert server._run_failed({}) is False


def test_digest_counts_failed_sends(team, monkeypatch):
    _set_cfg(team, "digestConfig", {"enabled": True})
    _set_cfg(team, "intakeNotifyEmail", "team@example.com")
    def boom(*a, **k): raise RuntimeError("SES down")
    monkeypatch.setattr(server, "send_email", boom)
    st = {}
    server.send_team_digests(stats=st)
    assert st["failed"] >= 1


# ── N-16 ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_lock_timeout_is_a_503_with_retry_after():
    import asyncio
    from starlette.requests import Request
    req = Request({"type": "http", "method": "PUT", "path": "/api/projects/1", "headers": [], "query_string": b""})
    r = asyncio.run(server._unhandled_exception_handler(req, sqlite3.OperationalError("database is locked")))
    assert r.status_code == 503 and r.headers["retry-after"] == "2"
    assert b"busy" in r.body
    r = asyncio.run(server._unhandled_exception_handler(req, RuntimeError("boom")))
    assert r.status_code == 500
