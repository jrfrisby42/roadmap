"""SEC-STAGE1 (design/code-review-2026-12.md, Stage 1): security fixes from the 2026-12 review.

S1  require_auth reads the user record: stored role wins, a deleted user is signed out, renewals carry
    the current role, and /audit runs the same checks.
S2  every password write ends the user's other sessions (tokenGen bump).
S3  other admins' email/role are protected from non-primary admins; /api/import runs the same users
    rules; only the primary admin's export carries password hashes.
S5  the Jira proxy takes real issue keys only, and only issues in the Organization's mapped Jira
    projects or linked to its items.
S6  /api/admin/reset-password and the Jira debug routes are gone.
S7  the post-Microsoft-sign-in return path refuses control characters.
"""
import base64
import json
import time

import pytest

import server


@pytest.fixture(autouse=True)
def _listed_statuses(team, allow_statuses):
    # RELEASE-C: the statuses these tests use must be in the Org's list (the server refuses any other).
    allow_statuses(team, "New", "Done", "Blocked", "Resolved", "Closed")



@pytest.fixture(autouse=True)
def _real_users(team):
    """The users these tests act as, with their REAL stored roles, before any token is minted."""
    for uname, role in (("editor1", "editor"), ("viewer1", "viewer"), ("contrib1", "contributor")):
        server.create_token(team, uname, role)   # conftest registers a missing user with this role


def _hdr(team, username, role, gen=0):
    return {"Authorization": f"Bearer {server.create_token(team, username, role, gen)}", "X-Team": team}


def _users(team):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT value FROM config WHERE key='users'").fetchone()["value"])


def _set_users(team, users):
    with server.db(team) as c:
        c.execute("UPDATE config SET value=? WHERE key='users'", (json.dumps(users),))


def _user(team, username):
    return next(u for u in _users(team) if u["username"] == username)


def _form_users(team):
    """The users array the way the Users admin form sends it: no password hashes."""
    out = []
    for u in _users(team):
        u = dict(u)
        u.pop("password", None)
        out.append(u)
    return out


def _add_admin(team, username, email=""):
    users = _users(team)
    users.append({"username": username, "role": "admin", "password": server.hash_password("secret99"),
                  "email": email})
    _set_users(team, users)


# ── S1: the user record decides ───────────────────────────────────────────────

def test_demoted_admin_token_loses_admin(client, team):
    # editor1 is stored as an editor; a token that still SAYS admin must not grant admin.
    r = client.put(f"/api/config/developers", headers=_hdr(team, "editor1", "admin"), json=["A"])
    assert r.status_code == 403


def test_promoted_user_gets_stored_role(client, team):
    users = _users(team)
    next(u for u in users if u["username"] == "viewer1")["role"] = "admin"
    _set_users(team, users)
    r = client.put(f"/api/config/developers", headers=_hdr(team, "viewer1", "viewer"), json=["A"])
    assert r.status_code == 200


def test_deleted_user_token_is_refused(client, team):
    hdr = _hdr(team, "viewer1", "viewer")
    assert client.get("/api/jira/status", headers=hdr).status_code == 200
    _set_users(team, [u for u in _users(team) if u["username"] != "viewer1"])
    r = client.get("/api/jira/status", headers=hdr)
    assert r.status_code == 401
    assert "account was removed" in r.json()["detail"]


def test_renewal_carries_the_stored_role(client, team):
    # A token past half-life is renewed; the renewal must carry the STORED role (editor), not the
    # admin role baked into the old token.
    exp = int(time.time()) + 100
    payload = f"{team}:editor1:admin:{exp}:0"
    tok = base64.urlsafe_b64encode(f"{payload}:{server._sign(payload)}".encode()).decode()
    r = client.get("/api/jira/status", headers={"Authorization": f"Bearer {tok}", "X-Team": team})
    assert r.status_code == 200
    renewed = server.decode_token(r.headers["X-Renew-Token"])
    assert renewed["role"] == "editor"


def test_audit_page_uses_stored_role_and_existence(client, team):
    tok = server.create_token(team, "editor1", "admin")
    r = client.get(f"/audit?team={team}", cookies={"frazil_session": tok}, follow_redirects=False)
    assert r.status_code == 403                    # demoted: the cookie's "admin" no longer counts
    ok = client.get(f"/audit?team={team}", cookies={"frazil_session": server.create_token(team, "admin", "admin")},
                    follow_redirects=False)
    assert ok.status_code == 200
    _set_users(team, [u for u in _users(team) if u["username"] != "editor1"])
    gone = client.get(f"/audit?team={team}", cookies={"frazil_session": tok}, follow_redirects=False)
    assert gone.status_code == 302


# ── S2: a password write ends other sessions ──────────────────────────────────

def test_self_password_change_ends_old_token(client, team):
    hdr = _hdr(team, "editor1", "editor")
    assert client.post("/api/users/self/password", headers=hdr, json={"password": "newpass1"}).status_code == 200
    assert client.get("/api/jira/status", headers=hdr).status_code == 401


def test_admin_password_change_ends_target_sessions(client, team):
    victim = _hdr(team, "editor1", "editor")
    r = client.post("/api/users/editor1/password", headers=_hdr(team, "admin", "admin"), json={"password": "newpass1"})
    assert r.status_code == 200
    assert client.get("/api/jira/status", headers=victim).status_code == 401


def test_admin_changing_own_password_keeps_this_session(client, team):
    old = _hdr(team, "admin", "admin")
    r = client.post("/api/users/admin/password", headers=old, json={"password": "newpass1"})
    assert r.status_code == 200
    fresh = r.headers.get("X-Renew-Token")
    assert fresh
    assert client.get("/api/jira/status", headers={"Authorization": f"Bearer {fresh}", "X-Team": team}).status_code == 200
    assert client.get("/api/jira/status", headers=old).status_code == 401


def test_forced_change_returns_a_working_token_and_ends_old_ones(client, team):
    old = _hdr(team, "editor1", "editor")
    r = client.post("/api/force-change-password", headers=old, json={"password": "newpass1"})
    assert r.status_code == 200
    new = {"Authorization": f"Bearer {r.json()['token']}", "X-Team": team}
    assert client.get("/api/jira/status", headers=new).status_code == 200
    assert client.get("/api/jira/status", headers=old).status_code == 401


def test_reset_link_ends_old_sessions(client, team):
    old = _hdr(team, "editor1", "editor")
    tok = server.make_password_token(team, "editor1", "reset", _user(team, "editor1").get("password", ""), 3600)
    assert client.post("/api/reset-password", json={"token": tok, "password": "newpass1"}).status_code == 200
    assert client.get("/api/jira/status", headers=old).status_code == 401


def test_users_list_password_edit_ends_target_sessions(client, team):
    victim = _hdr(team, "editor1", "editor")
    body = _form_users(team)
    next(u for u in body if u["username"] == "editor1")["password"] = "newpass1"
    assert client.put("/api/config/users", headers=_hdr(team, "admin", "admin"), json=body).status_code == 200
    assert client.get("/api/jira/status", headers=victim).status_code == 401
    # an unrelated save (no password sent) leaves sessions alone
    other = _hdr(team, "viewer1", "viewer")
    assert client.put("/api/config/users", headers=_hdr(team, "admin", "admin"), json=_form_users(team)).status_code == 200
    assert client.get("/api/jira/status", headers=other).status_code == 200


def test_own_password_edit_in_users_list_keeps_this_session(client, team):
    hdr = _hdr(team, "admin", "admin")
    body = _form_users(team)
    next(u for u in body if u["username"] == "admin")["password"] = "newpass1"
    r = client.put("/api/config/users", headers=hdr, json=body)
    assert r.status_code == 200
    fresh = r.headers.get("X-Renew-Token")
    assert fresh and client.get("/api/jira/status",
                                headers={"Authorization": f"Bearer {fresh}", "X-Team": team}).status_code == 200
    assert client.get("/api/jira/status", headers=hdr).status_code == 401


# ── S3: admin emails/roles, import, export ────────────────────────────────────

def test_non_primary_admin_cannot_change_primary_admin_email(client, team):
    users = _users(team)
    next(u for u in users if u["username"] == "admin")["email"] = "boss@frazil.com"
    _set_users(team, users)
    _add_admin(team, "admin2")
    body = _form_users(team)
    next(u for u in body if u["username"] == "admin")["email"] = "attacker@evil.example"
    r = client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"), json=body)
    assert r.status_code == 200
    assert _user(team, "admin")["email"] == "boss@frazil.com"


@pytest.mark.parametrize("field,value,msg", [
    ("email", "attacker@evil.example", "email"),
    ("role", "editor", "role"),
])
def test_non_primary_admin_cannot_change_another_admins_email_or_role(client, team, field, value, msg):
    _add_admin(team, "admin2")
    _add_admin(team, "admin3", email="three@frazil.com")
    body = _form_users(team)
    next(u for u in body if u["username"] == "admin3")[field] = value
    r = client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"), json=body)
    assert r.status_code == 403
    assert msg in r.json()["detail"]
    assert _user(team, "admin3")["role"] == "admin" and _user(team, "admin3")["email"] == "three@frazil.com"


def test_primary_admin_can_change_another_admins_email_and_role(client, team):
    _add_admin(team, "admin3", email="three@frazil.com")
    body = _form_users(team)
    a3 = next(u for u in body if u["username"] == "admin3")
    a3["email"] = "new3@frazil.com"; a3["role"] = "editor"
    assert client.put("/api/config/users", headers=_hdr(team, "admin", "admin"), json=body).status_code == 200
    assert _user(team, "admin3")["email"] == "new3@frazil.com" and _user(team, "admin3")["role"] == "editor"


def test_non_primary_admin_can_still_edit_own_and_non_admin_users(client, team):
    _add_admin(team, "admin2")
    body = _form_users(team)
    next(u for u in body if u["username"] == "admin2")["email"] = "two@frazil.com"
    next(u for u in body if u["username"] == "editor1")["role"] = "viewer"
    assert client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"), json=body).status_code == 200
    assert _user(team, "admin2")["email"] == "two@frazil.com" and _user(team, "editor1")["role"] == "viewer"


def test_import_users_go_through_the_same_rules(client, team):
    _add_admin(team, "admin2")
    primary_hash = _user(team, "admin")["password"]
    users = _users(team)
    for u in users:
        if u["username"] == "admin":
            u["password"] = server.hash_password("taken-over")
        if u["username"] == "admin2":
            u["builtin"] = True
    r = client.post("/api/import", headers=_hdr(team, "admin2", "admin"), json={"projects": [], "users": users})
    assert r.status_code == 200
    assert _user(team, "admin")["password"] == primary_hash        # primary admin's password restored
    assert not _user(team, "admin2").get("builtin")                 # builtin can't be forged by import


def test_refused_import_changes_nothing(client, team):
    _add_admin(team, "admin2")
    with server.db(team) as c:
        server._insert_project(c, {"name": "Keep me"})
    users = [u for u in _users(team) if u["username"] != "admin"]   # drops the primary admin
    r = client.post("/api/import", headers=_hdr(team, "admin2", "admin"), json={"projects": [], "users": users})
    assert r.status_code == 403
    with server.db(team) as c:
        assert c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
    assert any(u["username"] == "admin" for u in _users(team))


def test_export_password_hashes_only_for_primary_admin(client, team):
    _add_admin(team, "admin2")
    mine = client.get("/api/export", headers=_hdr(team, "admin", "admin")).json()
    assert any(u.get("password") for u in mine["config"]["users"])
    theirs = client.get("/api/export", headers=_hdr(team, "admin2", "admin")).json()
    assert not any("password" in u for u in theirs["config"]["users"])
    assert theirs["_meta"].get("passwordsOmitted") is True


def test_non_primary_admin_cannot_remove_another_admin(client, team):
    """Removing an admin, then adding them back under the same name with a new email/password, was a way
    round the rules above."""
    _add_admin(team, "admin2")
    _add_admin(team, "admin3", email="three@frazil.com")
    body = [u for u in _form_users(team) if u["username"] != "admin3"]
    r = client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"), json=body)
    assert r.status_code == 403 and "remove another admin" in r.json()["detail"]
    assert _user(team, "admin3")["email"] == "three@frazil.com"
    # the primary admin may; a non-primary admin may still remove a non-admin
    assert client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"),
                      json=[u for u in _form_users(team) if u["username"] != "viewer1"]).status_code == 200
    assert client.put("/api/config/users", headers=_hdr(team, "admin", "admin"), json=body).status_code == 200
    assert not any(u["username"] == "admin3" for u in _users(team))


# ── USER-RENAME-1: a rename keeps the person ──────────────────────────────────

def _rename(body, old, new):
    u = next(u for u in body if u["username"] == old)
    u["username"] = new
    u["_renamedFrom"] = old
    return body


def test_rename_keeps_password_link_and_generation(client, team):
    users = _users(team)
    ed = next(u for u in users if u["username"] == "editor1")
    ed.update(password=server.hash_password("secret99"), tokenGen=3, entraOid="oid-1")
    _set_users(team, users)
    r = client.put("/api/config/users", headers=_hdr(team, "admin", "admin"),
                   json=_rename(_form_users(team), "editor1", "ed.one"))
    assert r.status_code == 200
    u = _user(team, "ed.one")
    assert u["password"] == ed["password"] and u["tokenGen"] == 3 and u["entraOid"] == "oid-1"
    assert "_renamedFrom" not in u and not any(x["username"] == "editor1" for x in _users(team))
    with server.db(team) as c:
        row = c.execute("SELECT changes FROM audit_log WHERE action='user:rename'").fetchone()
    assert row and "ed.one" in row["changes"]


def test_self_rename_keeps_this_session(client, team):
    _add_admin(team, "admin2")
    hdr = _hdr(team, "admin2", "admin")
    r = client.put("/api/config/users", headers=hdr, json=_rename(_form_users(team), "admin2", "admin.two"))
    assert r.status_code == 200
    fresh = r.headers.get("X-Renew-Token")
    assert fresh and server.decode_token(fresh)["username"] == "admin.two"
    assert client.get("/api/jira/status", headers={"Authorization": f"Bearer {fresh}", "X-Team": team}).status_code == 200
    r = client.get("/api/jira/status", headers=hdr)        # the old name's token is gone
    assert r.status_code == 401 and "username was changed" in r.json()["detail"]


def test_non_primary_admin_cannot_rename_another_admin_or_the_primary(client, team):
    _add_admin(team, "admin2")
    _add_admin(team, "admin3")
    h = _hdr(team, "admin2", "admin")
    r = client.put("/api/config/users", headers=h, json=_rename(_form_users(team), "admin3", "admin3b"))
    assert r.status_code == 403 and "rename another admin" in r.json()["detail"]
    r = client.put("/api/config/users", headers=h, json=_rename(_form_users(team), "admin", "boss"))
    assert r.status_code == 403
    assert {"admin", "admin3"} <= {u["username"] for u in _users(team)}


def test_renamed_admin_keeps_the_other_admin_rules(client, team):
    """The primary admin may rename an admin; a non-primary admin still cannot then change their email."""
    _add_admin(team, "admin2")
    _add_admin(team, "admin3", email="three@frazil.com")
    assert client.put("/api/config/users", headers=_hdr(team, "admin", "admin"),
                      json=_rename(_form_users(team), "admin3", "admin3b")).status_code == 200
    body = _form_users(team)
    next(u for u in body if u["username"] == "admin3b")["email"] = "attacker@evil.example"
    assert client.put("/api/config/users", headers=_hdr(team, "admin2", "admin"), json=body).status_code == 403


# ── S5: Jira proxy keys + Organization scope ──────────────────────────────────

class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def jira_on(monkeypatch, client, team):
    monkeypatch.setattr(server, "jira_configured", lambda: True)
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append({"url": req.full_url, "data": json.loads(req.data) if req.data else None,
                      "method": req.get_method()})
        return _Resp({"issues": [], "fields": {}})

    monkeypatch.setattr(server, "urlopen", fake_urlopen)
    r = client.put("/api/config/jiraProjectMapping", headers=_hdr(team, "admin", "admin"), json={"Fraznet": "FRAZ"})
    assert r.status_code == 200
    return calls


def test_jira_tickets_never_joins_untrusted_text_into_jql(client, team, jira_on):
    r = client.post("/api/jira/tickets", headers=_hdr(team, "viewer1", "viewer"),
                    json={"tickets": ["FRAZ-1) OR (project = HR", "fraz-2", "HR-9"]})
    assert r.status_code == 200
    assert len(jira_on) == 1
    assert jira_on[0]["data"]["jql"] == "issueKey in (FRAZ-2)"   # injection dropped, HR not in scope


def test_jira_tickets_all_out_of_scope_makes_no_call(client, team, jira_on):
    r = client.post("/api/jira/tickets", headers=_hdr(team, "viewer1", "viewer"), json={"tickets": ["HR-1"]})
    assert r.status_code == 200 and r.json() == {}
    assert jira_on == []


def test_jira_issue_read_scope(client, team, jira_on):
    hdr = _hdr(team, "viewer1", "viewer")
    assert client.get("/api/jira/issue/HR-9", headers=hdr).status_code == 403
    assert client.get("/api/jira/issue/not-a-key", headers=hdr).status_code == 400
    assert jira_on == []
    assert client.get("/api/jira/issue/FRAZ-12", headers=hdr).status_code == 200
    assert jira_on[-1]["url"].endswith("/rest/api/3/issue/FRAZ-12?fields=summary,status,issuetype,project,assignee,priority,description")


def test_jira_issue_linked_to_an_item_is_in_scope(client, team, jira_on):
    with server.db(team) as c:
        server._insert_project(c, {"name": "Linked", "jiraTickets": ["OPS-5"]})
    assert client.get("/api/jira/issue/OPS-5", headers=_hdr(team, "viewer1", "viewer")).status_code == 200


@pytest.mark.parametrize("method,path,body", [
    ("put", "/api/jira/issue/HR-9", {"fields": {"summary": "x"}}),
    ("post", "/api/jira/transition/HR-9", {"status": "Done"}),
    ("post", "/api/jira/comment/HR-9", {"text": "hi"}),
    ("delete", "/api/jira/issue/HR-9", None),
])
def test_jira_writes_refuse_out_of_scope_issues(client, team, jira_on, method, path, body):
    kw = {"headers": _hdr(team, "admin", "admin")}
    if body is not None:
        kw["json"] = body
    r = getattr(client, method)(path, **kw)
    assert r.status_code == 403
    assert jira_on == []


def test_jira_off_for_the_org_refuses_everything(client, team, jira_on):
    client.put("/api/config/jiraEnabled", headers=_hdr(team, "admin", "admin"), json=False)
    assert client.get("/api/jira/issue/FRAZ-1", headers=_hdr(team, "viewer1", "viewer")).status_code == 403
    assert jira_on == []


def test_link_issue_requires_a_real_key(client, team, jira_on):
    r = client.post("/api/jira/link-issue", headers=_hdr(team, "admin", "admin"),
                    json={"ticket": "FRAZ-1?expand=x", "item_id": 1})
    assert r.status_code == 400


def test_link_issue_only_in_mapped_projects(client, team, jira_on):
    """J.R. 2026-12-15: a new link must be in a mapped Jira project (linking is what puts an issue in scope)."""
    with server.db(team) as c:
        pid = server._insert_project(c, {"name": "Item"})
    r = client.post("/api/jira/link-issue", headers=_hdr(team, "editor1", "editor"),
                    json={"ticket": "HR-9", "item_id": pid})
    assert r.status_code == 403 and "mapped Jira projects" in r.json()["detail"]
    assert jira_on == []                                      # not even read
    assert client.post("/api/jira/link-issue", headers=_hdr(team, "editor1", "editor"),
                       json={"ticket": "FRAZ-9", "item_id": pid}).status_code == 200


def test_item_save_cannot_add_an_unmapped_key(client, team, jira_on):
    ed = _hdr(team, "editor1", "editor")
    with server.db(team) as c:
        pid = server._insert_project(c, {"name": "Legacy", "status": "New", "jiraTickets": ["OPS-5"]})
    item = next(p for p in client.get("/api/all", headers=ed).json()["projects"] if p["id"] == pid)
    r = client.put(f"/api/projects/{pid}", headers=ed, json={**item, "jiraTickets": ["OPS-5", "HR-9"]})
    assert r.status_code == 403 and "HR-9" in r.json()["detail"]
    r = client.put(f"/api/projects/{pid}", headers=ed, json={**item, "jiraTickets": ["OPS-5", "FRAZ-3"], "name": "x"})
    assert r.status_code == 200                               # an older link is kept; a mapped one is added
    r = client.post("/api/projects", headers=ed, json={"name": "New", "status": "New", "jiraTickets": ["HR-1"]})
    assert r.status_code == 403
    assert client.get("/api/jira/issue/HR-9", headers=ed).status_code == 403


def test_create_issue_only_in_mapped_projects(client, team, jira_on):
    r = client.post("/api/jira/create-issue", headers=_hdr(team, "editor1", "editor"),
                    json={"project_key": "HR", "issue_type": "Task", "item_name": "x"})
    assert r.status_code == 403
    assert jira_on == []


# ── S6 / S7 ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("post", "/api/admin/reset-password"),
    ("post", "/api/jira/search-raw"),
    ("get", "/api/jira/children/FRAZ-1"),
])
def test_removed_routes_are_gone(client, team, method, path):
    r = getattr(client, method)(path, headers=_hdr(team, "admin", "admin"),
                                **({"json": {"secret": "x", "team": team}} if method == "post" else {}))
    assert r.status_code in (404, 405) or "text/html" in r.headers.get("content-type", "")


@pytest.mark.parametrize("ret,expected", [
    ("/\t/evil.example", "/"),
    ("/\n/evil.example", "/"),
    ("/ /evil.example", "/"),
    ("//evil.example", "/"),
    ("/item/42?panel=1", "/item/42?panel=1"),
    ("/list", "/list"),
])
def test_sso_return_path(ret, expected):
    assert server._sso_safe_ret(ret) == expected
