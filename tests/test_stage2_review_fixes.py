"""Stage 2 of the 2026-12 code review: fixes from the outside review of the build (2026-12-15).

#1  the server's recurring release never touches a Transferred / Duplicate item (they are terminal by
    construction but never in an Org's statusIsTerminal map).
#2  AssetHub link writes read and write under one lock; Refresh calls AssetHub with no lock and merges only
    the cache into a fresh read (a status change made meanwhile survives).
#3  bcrypt never runs while the write lock is held (users save, JSON import, reset link).
#5  a bulk close emails no reporter (J.R., 2026-12-15); a single close still does.
#6  the per-page-load reminder check and the baselines read take no write lock when there is nothing to write.
#7  JSON import: per-item rows of items not in the file go; a file from another Org keeps none of this Org's
    per-item rows; a file naming no Org drops the access grants; digit-string ids are kept; a huge id is a 422;
    key counters move past the imported keys.
#8  "Create Jira issue" retry: same requested type only, never an issue already on the item, waits for an
    attempt still running, searches again after a failed one, and adds the remote link on reuse.
#9  the Blocked flag closes on every saved item that is not in Blocked (bulk + recurring release).
#10 the Jira assignee-map seed does not bring back an entry an admin removed during the Jira call; a sprints
    save checks the mirrored sprints on the locked read; the Jira re-parent decides again on a fresh read.
Round 2: an import unlinks (never deletes) a to-do whose item is not kept.
"""
import json
import sqlite3

import pytest

import server


def _hdr(team, username, role):
    return {"Authorization": f"Bearer {server.create_token(team, username, role)}", "X-Team": team}


def _blob(team, pid):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()["data"])


def _item(team, **f):
    with server.db(team) as c:
        return server._insert_project(c, {"name": "Thing", "status": "Approved", **f})


def _set_cfg(team, **kv):
    with server.db(team) as c:
        for k, v in kv.items():
            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (k, json.dumps(v)))


def _users(team):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT value FROM config WHERE key='users'").fetchone()["value"])


STATUS_CFG = {
    "statuses": ["Backlogged", "Approved", "In Progress", "Blocked", "Released", "Done"],
    "statusIsActive": {"In Progress": True},
    "statusIsTerminal": {"Released": True, "Done": True},
    "statusIsReleased": {"Released": True},
    "statusIsBlocked": {"Blocked": True},
    "statusIsDefault": {"Approved": True},
}


def _blocked_flag(team, pid):
    with server.db(team) as c:
        return c.execute("INSERT INTO activities(activity_type, item_id, status, created_ts) "
                         "VALUES('Blocked', ?, 'Open', '2026-12-01')", (pid,)).lastrowid


def _flag_status(team, aid):
    with server.db(team) as c:
        return c.execute("SELECT status FROM activities WHERE id=?", (aid,)).fetchone()["status"]


def _lock_free(team):
    """True when another connection could take the write lock right now (no one holds it)."""
    con = sqlite3.connect(server.team_db_path(team), timeout=0)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()


class _Holder:
    """Hold the Org's write lock from another connection (a long writer elsewhere)."""
    def __init__(self, team):
        self.con = sqlite3.connect(server.team_db_path(team), timeout=0)

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, *a):
        self.con.rollback()
        self.con.close()


# ── #1 + #9: the recurring release ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("reserved", sorted(server.RESERVED_TERMINAL_STATUSES))
def test_recurring_release_leaves_transferred_and_duplicate_items_alone(team, monkeypatch, reserved):
    _set_cfg(team, **STATUS_CFG)
    monkeypatch.setattr(server, "_sync_recurrence_child_statuses", lambda *a, **k: {"updated": 0})
    pid = _item(team, status=reserved, recurrence="weekly", start="2026-12-01", due="2026-12-08")
    out = server._auto_release_recurring(team, today_iso="2026-12-15")
    assert out == {"released": 0, "spawned": 0, "respawned": 0, "errors": 0}
    p = _blob(team, pid)
    assert p["status"] == reserved and not p.get("completedAt") and not p.get("releaseDate")
    with server.db(team) as c:
        assert not c.execute("SELECT 1 FROM projects WHERE json_extract(data,'$.recurrence_parent')=?",
                             (pid,)).fetchone()


def test_recurring_release_out_of_blocked_closes_the_blocked_flag(team, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    monkeypatch.setattr(server, "_sync_recurrence_child_statuses", lambda *a, **k: {"updated": 0})
    pid = _item(team, status="Blocked", recurrence="weekly", start="2026-12-01", due="2026-12-08")
    aid = _blocked_flag(team, pid)
    assert server._auto_release_recurring(team, today_iso="2026-12-15")["released"] == 1
    assert _flag_status(team, aid) == "Auto-Cleared"


# ── #5 + #9: bulk edit ──────────────────────────────────────────────────────────────────────────────────
def test_bulk_close_emails_no_reporter(client, team, admin_headers, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    sent = []
    monkeypatch.setattr(server, "_notify_reporter_status", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(server, "send_email", lambda *a, **k: sent.append(a))
    pid = _item(team, source="portal", reporter="Pat", reporterEmail="pat@example.com")
    r = client.post("/api/items/bulk", headers=admin_headers, json={"ids": [pid], "patch": {"status": "Done"}})
    assert r.status_code == 200 and r.json()["updated"] == 1
    assert sent == []


def test_single_close_still_emails_the_reporter(client, team, admin_headers, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    sent = []
    monkeypatch.setattr(server, "_notify_reporter_status", lambda *a, **k: sent.append(a))
    pid = _item(team, source="portal", reporter="Pat", reporterEmail="pat@example.com")
    p = _blob(team, pid)
    r = client.put(f"/api/projects/{pid}", headers=admin_headers, json={**p, "id": pid, "status": "Done"})
    assert r.status_code == 200 and len(sent) == 1


def test_bulk_save_closes_a_stray_blocked_flag_like_a_single_save(client, team, admin_headers):
    _set_cfg(team, **STATUS_CFG)
    a = _item(team, status="In Progress")             # not Blocked, but a flag was left open
    b = _item(team, status="Approved")
    fa, fb = _blocked_flag(team, a), _blocked_flag(team, b)
    client.post("/api/items/bulk", headers=admin_headers, json={"ids": [a], "patch": {"priority": "High"}})
    assert _flag_status(team, fa) == "Auto-Cleared"
    client.post("/api/items/bulk", headers=admin_headers, json={"ids": [b], "patch": {"status": "Blocked"}})
    assert _flag_status(team, fb) == "Open"            # moving INTO Blocked keeps it


# ── #2: AssetHub ────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_assethub(monkeypatch):
    monkeypatch.setattr(server, "_require_assethub", lambda team: None)
    monkeypatch.setattr(server, "AssetHubClient", lambda *a, **k: object())


def test_asset_refresh_keeps_a_status_change_made_during_the_assethub_calls(client, team, admin_headers,
                                                                            fake_assethub, monkeypatch):
    _set_cfg(team, **STATUS_CFG)
    a1 = "11111111-1111-4111-8111-111111111111"
    pid = _item(team, assetLinks=[{"publicId": a1, "role": "related"}],
                assetCache={a1: {"asset": {"asset_tag": "OLD"}, "state": "ok"}})
    locks = []

    def fetch(client_, pubid):
        locks.append(_lock_free(team))                   # no lock held across the AssetHub call
        with server.db(team) as c:                       # someone changes the status meanwhile
            p = json.loads(c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()["data"])
            p["status"] = "In Progress"
            server._save_project(c, pid, p)
        return {"asset_tag": "NEW"}
    monkeypatch.setattr(server, "_assethub_fetch_asset", fetch)
    r = client.post(f"/api/items/{pid}/asset-links/refresh", headers=admin_headers)
    assert r.status_code == 200 and locks == [True]
    p = _blob(team, pid)
    assert p["status"] == "In Progress" and p["assetCache"][a1]["asset"]["asset_tag"] == "NEW"


def test_asset_refresh_does_not_bring_back_an_asset_unlinked_meanwhile(client, team, admin_headers,
                                                                        fake_assethub, monkeypatch):
    a1 = "11111111-1111-4111-8111-111111111111"
    pid = _item(team, assetLinks=[{"publicId": a1, "role": "related"}], assetCache={})

    def fetch(client_, pubid):
        with server.db(team) as c:
            p = json.loads(c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()["data"])
            p["assetLinks"] = []
            server._save_project(c, pid, p)
        return {"asset_tag": "NEW"}
    monkeypatch.setattr(server, "_assethub_fetch_asset", fetch)
    client.post(f"/api/items/{pid}/asset-links/refresh", headers=admin_headers)
    assert _blob(team, pid).get("assetCache") == {}


# ── #3: bcrypt outside the lock ─────────────────────────────────────────────────────────────────────────
@pytest.fixture
def hash_probe(monkeypatch, team):
    seen = []

    def fake_hash(plain):
        seen.append(_lock_free(team))
        return "$2b$12$fake" + plain
    monkeypatch.setattr(server, "hash_password", fake_hash)
    return seen


def test_users_save_hashes_before_taking_the_lock(client, team, admin_headers, hash_probe):
    users = _users(team) + [{"username": "newbie", "role": "viewer", "password": "secret99"}]
    r = client.put("/api/config/users", headers=admin_headers, json=users)
    assert r.status_code == 200
    assert hash_probe == [True]
    assert next(u for u in _users(team) if u["username"] == "newbie")["password"] == "$2b$12$fakesecret99"


def test_import_hashes_before_taking_the_lock(client, team, admin_headers, hash_probe):
    users = _users(team) + [{"username": "newbie", "role": "viewer", "password": "secret99"}]
    r = client.post("/api/import", headers=admin_headers, json={"projects": [], "users": users})
    assert r.status_code == 200 and hash_probe == [True]


def test_reset_link_hashes_before_taking_the_lock(client, team, hash_probe):
    admin = next(u for u in _users(team) if u["username"] == "admin")
    tok = server.make_password_token(team, "admin", "reset", admin.get("password", ""), server._RESET_TTL)
    r = client.post("/api/reset-password", json={"token": tok, "password": "brandnew1"})
    assert r.status_code == 200 and hash_probe == [True]


# ── #6: no lock when there is nothing to write ──────────────────────────────────────────────────────────
def test_reminder_check_with_nothing_due_does_not_wait_for_the_lock(client, team, admin_headers, monkeypatch):
    asked = []
    monkeypatch.setattr(server, "db", _fail_fast_db(server.db, asked))
    with _Holder(team):
        r = client.post("/api/my/reminders/check", headers=admin_headers)
    assert r.status_code == 200 and r.json() == {"created": 0} and asked == []


def test_baselines_read_does_not_wait_for_the_lock_once_taken(client, team, admin_headers, monkeypatch):
    assert client.get("/api/baselines", headers=admin_headers).status_code == 200   # takes this quarter's
    asked = []
    monkeypatch.setattr(server, "db", _fail_fast_db(server.db, asked))
    with _Holder(team):
        r = client.get("/api/baselines", headers=admin_headers)
    assert r.status_code == 200 and len(r.json()["baselines"]) == 1 and asked == []


def test_key_backfill_with_nothing_to_do_does_not_wait_for_the_lock(team, monkeypatch):
    _item(team, itemKey="FRAZ-1")
    server._backfill_item_departments(team)            # built once (sets its marker)
    asked = []
    monkeypatch.setattr(server, "db", _fail_fast_db(server.db, asked))
    with _Holder(team):
        assert server._backfill_item_keys(team) == 0
        assert server._backfill_item_departments(team) == -1
    assert asked == []


def _fail_fast_db(real, asked):
    """db() that records every write-lock request in `asked` and fails it at once instead of waiting 5s (a route
    that swallows the error still shows up in `asked`)."""
    from contextlib import contextmanager

    @contextmanager
    def fast(team, immediate=False):
        if immediate:
            asked.append(team)
            raise AssertionError("took the write lock with nothing to write")
        with real(team) as c:
            yield c
    return fast


# ── #7: JSON import ─────────────────────────────────────────────────────────────────────────────────────
def _grant(team, pid, who="carl"):
    with server.db(team) as c:
        c.execute("INSERT OR REPLACE INTO item_access_grants(item_id, username, reason) VALUES(?,?,'mention')",
                  (pid, who))


def _count(team, table, pid):
    with server.db(team) as c:
        return c.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE item_id=?", (pid,)).fetchone()["n"]


def test_import_from_another_org_keeps_none_of_this_orgs_item_rows(client, team, admin_headers):
    pid = _item(team, name="Ours")
    _grant(team, pid)
    server._add_watchers(team, pid, ["admin"])
    r = client.post("/api/import", headers=admin_headers,
                    json={"projects": [{"id": pid, "name": "Theirs"}], "sourceTeam": "someotherorg"})
    assert r.status_code == 200 and _blob(team, pid)["name"] == "Theirs"
    assert _count(team, "item_access_grants", pid) == 0 and _count(team, "watchers", pid) == 0


def test_import_from_this_org_keeps_its_item_rows(client, team, admin_headers):
    pid = _item(team, name="Ours")
    _grant(team, pid)
    server._add_watchers(team, pid, ["admin"])
    r = client.post("/api/import", headers=admin_headers,
                    json={"projects": [{"id": pid, "name": "Ours"}], "sourceTeam": team})
    assert r.status_code == 200
    assert _count(team, "item_access_grants", pid) == 1 and _count(team, "watchers", pid) == 1


def test_import_from_an_unnamed_file_drops_only_the_access_grants(client, team, admin_headers):
    pid = _item(team, name="Ours")
    _grant(team, pid)
    server._add_watchers(team, pid, ["admin"])
    client.post("/api/import", headers=admin_headers, json={"projects": [{"id": pid, "name": "Ours"}]})
    assert _count(team, "item_access_grants", pid) == 0 and _count(team, "watchers", pid) == 1


def test_import_drops_rows_of_items_not_in_the_file(client, team, admin_headers):
    gone = _item(team, name="Gone")
    _grant(team, gone)
    server._add_watchers(team, gone, ["admin"])
    client.post("/api/import", headers=admin_headers,
                json={"projects": [{"name": "New one"}], "sourceTeam": team})
    assert _count(team, "item_access_grants", gone) == 0 and _count(team, "watchers", gone) == 0


def test_import_keeps_digit_string_ids_and_refuses_a_huge_one(client, team, admin_headers):
    r = client.post("/api/import", headers=admin_headers, json={"projects": [{"id": "12", "name": "Twelve"}]})
    assert r.status_code == 200 and _blob(team, 12)["name"] == "Twelve"
    keep = _item(team, name="Still here")
    r = client.post("/api/import", headers=admin_headers, json={"projects": [{"id": 2 ** 70, "name": "Huge"}]})
    assert r.status_code == 422 and _blob(team, keep)["name"] == "Still here"


def _todo(team, pid, who="admin"):
    with server.db(team) as c:
        return c.execute("INSERT INTO todos(username,title,created_ts,updated_ts,item_id,item_key) "
                         "VALUES(?,?,'2026-12-01','2026-12-01',?,'FRAZ-1')", (who, "Chase it", pid)).lastrowid


def _todo_link(team, tid):
    with server.db(team) as c:
        r = c.execute("SELECT item_id, item_key FROM todos WHERE id=?", (tid,)).fetchone()
        return (r["item_id"], r["item_key"]) if r else "deleted"


def test_import_unlinks_todos_of_items_it_does_not_keep(client, team, admin_headers):
    kept, gone = _item(team, name="Kept"), _item(team, name="Gone")
    t_kept, t_gone = _todo(team, kept), _todo(team, gone)
    client.post("/api/import", headers=admin_headers,
                json={"projects": [{"id": kept, "name": "Kept"}], "sourceTeam": team})
    assert _todo_link(team, t_kept) == (kept, "FRAZ-1")
    assert _todo_link(team, t_gone) == (None, None)          # the to-do stays, without its link


def test_import_from_another_org_unlinks_every_todo(client, team, admin_headers):
    pid = _item(team, name="Ours")
    tid = _todo(team, pid)
    client.post("/api/import", headers=admin_headers,
                json={"projects": [{"id": pid, "name": "Theirs"}], "sourceTeam": "someotherorg"})
    assert _todo_link(team, tid) == (None, None)


def test_import_moves_the_key_counter_past_the_imported_keys(client, team, admin_headers):
    client.post("/api/import", headers=admin_headers,
                json={"projects": [{"id": 5, "name": "Old", "itemKey": "FRAZ-40"}]})
    with server.db(team) as c:
        p = {"name": "Fresh"}
        server._assign_item_key(c, p)
    assert p["itemKey"] == "FRAZ-41"


# ── #8: "Create Jira issue" retry ───────────────────────────────────────────────────────────────────────
@pytest.fixture
def fake_jira(monkeypatch, jira_mapped):
    calls = {"posts": [], "found": [], "searches": 0, "remote": [], "remote_have": [], "fail": None}

    def req(method, path, payload=None, timeout=10):
        if "search/jql" in path:
            calls["searches"] += 1
            found = calls["found"][calls["searches"] - 1] if calls["searches"] <= len(calls["found"]) \
                else (calls["found"][-1] if calls["found"] else None)
            return {"issues": [{"key": found[0], "properties": {"flow.item": found[1]}}] if found else []}
        if method == "POST" and path == "/rest/api/3/issue":
            if calls["fail"]:
                raise server.HTTPException(503, calls["fail"])
            calls["posts"].append(payload)
            return {"key": f"FRAZ-{100 + len(calls['posts'])}"}
        if path.endswith("/remotelink"):
            if method == "GET":
                return calls["remote_have"]
            calls["remote"].append(path)
            return {}
        return {}
    monkeypatch.setattr(server, "_jira_req", req)
    monkeypatch.setattr(server, "jira_configured", lambda: True)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    return calls


def _create(client, headers, pid, **extra):
    return client.post("/api/jira/create-issue", headers=headers,
                       json={"item_id": pid, "item_name": "Make it", "project_key": "FRAZ", **extra})


def test_the_marker_records_the_requested_type(client, team, admin_headers, fake_jira):
    pid = _item(team)
    _create(client, admin_headers, pid, issue_type="Bug")
    assert fake_jira["posts"][0]["properties"][0]["value"] == {"team": team, "item": str(pid), "type": "Bug"}


def test_a_different_type_is_a_new_issue_not_a_retry(client, team, admin_headers, fake_jira):
    pid = _item(team)
    fake_jira["found"] = [("FRAZ-77", {"team": team, "item": str(pid), "type": "Story"})]
    r = _create(client, admin_headers, pid, issue_type="Bug")
    assert r.json()["key"] == "FRAZ-101" and len(fake_jira["posts"]) == 1


def test_an_issue_already_on_the_item_is_not_reused(client, team, admin_headers, fake_jira):
    pid = _item(team, jiraTickets=["FRAZ-77"])
    fake_jira["found"] = [("FRAZ-77", {"team": team, "item": str(pid), "type": "Task"})]
    r = _create(client, admin_headers, pid, known_keys=["FRAZ-77"])
    assert r.json()["key"] == "FRAZ-101" and not r.json().get("reused")


def test_a_retry_while_the_first_try_is_still_running_waits(client, team, admin_headers, fake_jira):
    pid = _item(team)
    server.write_audit(team, "jira:create-start", "admin", pid, "Make it", changes={"project": "FRAZ"})
    r = _create(client, admin_headers, pid)
    assert r.status_code == 409 and fake_jira["posts"] == []


def test_after_a_failed_try_the_search_is_repeated_while_jira_catches_up(client, team, admin_headers, fake_jira):
    pid = _item(team)
    fake_jira["fail"] = "timed out"
    assert _create(client, admin_headers, pid).status_code == 503        # Jira made it, Flow never heard back
    fake_jira["fail"] = None
    fake_jira["found"] = [None, ("FRAZ-77", {"team": team, "item": str(pid), "type": "Task"})]   # index lags
    fake_jira["searches"] = 0
    r = _create(client, admin_headers, pid)
    assert r.json()["key"] == "FRAZ-77" and r.json()["reused"] is True and fake_jira["posts"] == []
    assert fake_jira["searches"] == 2


def test_a_reused_issue_gets_its_remote_link_once(client, team, admin_headers, fake_jira):
    pid = _item(team)
    fake_jira["found"] = [("FRAZ-77", {"team": team, "item": str(pid)})]
    _create(client, admin_headers, pid, roadmap_base_url="https://flow.example")
    assert fake_jira["remote"] == ["/rest/api/3/issue/FRAZ-77/remotelink"]
    fake_jira["remote"].clear()
    fake_jira["remote_have"] = [{"object": {"url": f"https://flow.example/index.html?item={pid}"}}]
    server.write_audit(team, "jira:create-failed", "admin", pid, "Make it", changes={"project": "FRAZ"})
    _create(client, admin_headers, pid, roadmap_base_url="https://flow.example")
    assert fake_jira["remote"] == []


# ── #10: assignee-map seed ──────────────────────────────────────────────────────────────────────────────
def test_seed_does_not_revive_an_entry_removed_during_the_jira_call(client, team, admin_headers, monkeypatch):
    _set_cfg(team, jiraAssigneeMap={"acc-old": "admin"})
    monkeypatch.setattr(server, "jira_configured", lambda: True)

    def jira_users(t):
        _set_cfg(team, jiraAssigneeMap={})              # an admin removes the entry meanwhile
        return []
    monkeypatch.setattr(server, "_jira_assignable_users", jira_users)
    monkeypatch.setattr(server, "_seed_assignee_map",
                        lambda ju, fu, existing, users=None: ({**existing, "acc-new": "admin"}, 1, [], []))
    r = client.post("/api/jira/seed-assignee-map", headers=admin_headers, json={})
    assert r.status_code == 200
    with server.db(team) as c:
        cur = json.loads(c.execute("SELECT value FROM config WHERE key='jiraAssigneeMap'").fetchone()["value"])
    assert cur == {"acc-new": "admin"}


# ── #10: sprints save ──────────────────────────────────────────────────────────────────────────────────
def test_sprints_save_checks_the_mirrored_sprints_on_the_locked_read(client, team, admin_headers, monkeypatch):
    mirrored = {"id": "j-7", "name": "Jira sprint 7", "state": "Active", "jiraSource": {"id": 7}}
    _set_cfg(team, sprints=[mirrored])
    # A view of the sprints from before the Jira mirror's last run (the old code checked this copy, read
    # before its write, so a mirror run in between could be undone).
    monkeypatch.setattr(server, "_read_sprints", lambda t: [])
    r = client.put("/api/sprints", headers=admin_headers, json={"sprints": []})
    assert r.status_code == 409
    with server.db(team) as c:
        assert json.loads(c.execute("SELECT value FROM config WHERE key='sprints'").fetchone()["value"]) == [mirrored]


# ── #10: Jira re-parent ─────────────────────────────────────────────────────────────────────────────────
def test_reparent_skips_a_child_unlinked_since_the_scan(team, monkeypatch):
    rec = _item(team, name="Monthly", recurrence="monthly", jiraTickets=["FRAZ-1"])
    other = _item(team, name="Other parent")
    _item(team, name="Copy here", parent=rec, jiraTickets=["FRAZ-2"])
    moved = _item(team, name="Under the other", parent=other, jiraTickets=["FRAZ-2"])
    monkeypatch.setattr(server, "_get_jira_children",
                        lambda t: [{"key": "FRAZ-2", "summary": "Sub", "status": "To Do"}])
    real, done = server.db, []

    def db(t, immediate=False):
        if immediate and not done:                         # someone unlinks FRAZ-2 just before the move
            done.append(1)
            with real(t) as c:
                p = server._get_item_blob(c, moved)
                p["jiraTickets"] = []
                server._save_project(c, moved, p)
        return real(t, immediate=immediate)
    monkeypatch.setattr(server, "db", db)
    server._do_sync_children(rec, _blob(team, rec), team, "admin")
    monkeypatch.setattr(server, "db", real)
    assert done and _blob(team, moved)["parent"] == other
    with server.db(team) as c:
        assert not c.execute("SELECT 1 FROM audit_log WHERE project_id=? AND changes LIKE '%jira_reparent%'",
                             (moved,)).fetchone()
