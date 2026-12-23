"""Release D (code review 2026-12-22 H-7, M-6): saves.

H-7: the page sent the whole item on every save, so a tab open for a while put back fields other people had changed
since. The page now sends only the fields it changed; the server must treat a missing field as "unchanged" (the
Parallel Resources lock and the weeks rule used to read a missing field as 1 / 0), and a Team pick counts only when
the save changes the Team. M-6: whole-list config saves carry the version the page loaded (X-Config-Base); a save
over a list someone else changed since is refused with 409.
"""
import json

import server


def _hdr(team, user="admin", role="admin", **extra):
    return {"Authorization": f"Bearer {server.create_token(team, user, role)}", "X-Team": team, **extra}


def _cfg(team, key):
    with server.db(team) as c:
        row = c.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def _active_status(team):
    with server.db(team) as c:
        c.execute("INSERT INTO config(key,value) VALUES('statusIsActive',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps({"In Progress": True}),))
    return "In Progress"


def _create(client, team, **fields):
    r = client.post("/api/projects", json={"name": "Item", "status": "Planned", **fields}, headers=_hdr(team))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _put(client, team, pid, **fields):
    return client.put(f"/api/projects/{pid}", json=fields, headers=_hdr(team))


# ── H-7: a save that sends only what it changed ───────────────────────────────────────────────────────
def test_a_partial_save_leaves_the_other_fields_alone(client, team):
    pid = _create(client, team, assignee="", description="<p>one</p>", notes="keep")
    assert _put(client, team, pid, notes="newer").status_code == 200          # someone else's change
    r = _put(client, team, pid, description="<p>two</p>")                      # this tab: description only
    assert r.status_code == 200
    with server.db(team) as c:
        p = server._get_item_blob(c, pid)
    assert p["notes"] == "newer" and p["description"] == "<p>two</p>"


def test_an_active_item_saves_without_resending_parallel_resources(client, team):
    pid = _create(client, team, parallelResources=2)
    assert _put(client, team, pid, status=_active_status(team)).status_code == 200
    r = _put(client, team, pid, name="Renamed")                                 # no parallelResources in the body
    assert r.status_code == 200, r.text
    assert r.json()["parallelResources"] == 2
    assert _put(client, team, pid, parallelResources=3).status_code == 422      # a real change is still refused


def test_the_weeks_rule_checks_the_pair_as_stored(client, team):
    pid = _create(client, team, dueWeeks=3)
    r = _put(client, team, pid, testWeeks=3)                                    # only one of the two sent
    assert r.status_code == 422 and "cannot equal or exceed" in r.text
    assert _put(client, team, pid, testWeeks=1).status_code == 200
    assert _put(client, team, pid, dueWeeks=1).status_code == 422


USERS = [
    {"username": "admin", "role": "admin", "builtin": True},
    {"username": "sam", "role": "editor", "ownerFilter": "Everest"},
    {"username": "amir", "role": "admin", "ownerFilter": "Kilimanjaro"},
]


def test_team_follows_the_assignee_when_the_save_only_carries_the_old_team(client, team):
    assert client.put("/api/config/users", json=USERS, headers=_hdr(team)).status_code == 200
    pid = _create(client, team, assignee="sam")                                 # -> Everest
    r = _put(client, team, pid, assignee="amir", dev="Everest")                 # the old Team, unchanged
    assert r.status_code == 200 and r.json()["dev"] == "Kilimanjaro"
    r = _put(client, team, pid, assignee="sam", dev="Rainier")                  # a real pick still wins
    assert r.status_code == 200 and r.json()["dev"] == "Rainier"


# ── M-6: whole-list saves carry a version ─────────────────────────────────────────────────────────────
def test_api_all_and_the_list_gets_hand_out_the_same_version(client, team):
    allv = client.get("/api/all", headers=_hdr(team)).json()["configVersions"]
    assert "users" not in allv
    for path, key in (("/api/releases", "releases"), ("/api/sprints", "sprints"), ("/api/boards", "boards"),
                      ("/api/assignment-types", "assignmentTypes")):
        r = client.get(path, headers=_hdr(team))
        assert r.status_code == 200
        if key in allv:
            assert r.headers["X-Config-Version"] == allv[key]
        else:
            assert r.headers["X-Config-Version"] == server._cfg_ver("")


def _rel(rid):
    return {"id": rid, "name": rid, "state": "Unreleased"}


def test_a_stale_release_list_is_refused(client, team):
    v0 = client.get("/api/releases", headers=_hdr(team)).headers["X-Config-Version"]
    a = client.put("/api/releases", json={"releases": [_rel("r1")]}, headers=_hdr(team, **{"X-Config-Base": v0}))
    assert a.status_code == 200
    v1 = a.headers["X-Config-Version"]
    assert v1 != v0
    # a second tab saves from the list it loaded before the first save: refused, r1 survives
    b = client.put("/api/releases", json={"releases": [_rel("r2")]}, headers=_hdr(team, **{"X-Config-Base": v0}))
    assert b.status_code == 409 and "Reload" in b.json()["detail"]
    assert [r["id"] for r in _cfg(team, "releases")] == ["r1"]
    # with the current version it goes through
    c = client.put("/api/releases", json={"releases": [_rel("r1"), _rel("r2")]},
                   headers=_hdr(team, **{"X-Config-Base": v1}))
    assert c.status_code == 200
    assert [r["id"] for r in _cfg(team, "releases")] == ["r1", "r2"]


def test_a_save_without_a_version_is_still_accepted(client, team):
    # a tab loaded before this release sends no X-Config-Base
    assert client.put("/api/releases", json={"releases": [_rel("r9")]}, headers=_hdr(team)).status_code == 200


def test_stale_sprints_boards_and_assignment_types_are_refused(client, team):
    for path, key, body in (("/api/sprints", "sprints", {"sprints": []}),
                            ("/api/boards", "boards", {"boards": []}),
                            ("/api/assignment-types", "assignmentTypes",
                             {"assignmentTypes": _cfg(team, "assignmentTypes") or []})):
        r = client.put(path, json=body, headers=_hdr(team, **{"X-Config-Base": "0000000000000000"}))
        assert r.status_code == 409, (path, r.text)
        good = client.get(path, headers=_hdr(team)).headers["X-Config-Version"]
        r = client.put(path, json=body, headers=_hdr(team, **{"X-Config-Base": good}))
        assert r.status_code == 200, (path, r.text)
        assert r.headers["X-Config-Version"]


def test_a_stale_config_key_is_refused_and_users_is_not_versioned(client, team):
    v = client.get("/api/all", headers=_hdr(team)).json()["configVersions"]["delayReasons"]
    reasons = _cfg(team, "delayReasons")
    r = client.put("/api/config/delayReasons", json=reasons + ["Other"], headers=_hdr(team, **{"X-Config-Base": v}))
    assert r.status_code == 200
    r2 = client.put("/api/config/delayReasons", json=reasons, headers=_hdr(team, **{"X-Config-Base": v}))
    assert r2.status_code == 409
    assert _cfg(team, "delayReasons") == reasons + ["Other"]
    assert r.headers["X-Config-Version"] == server._cfg_ver(json.dumps(reasons + ["Other"]))
    users = _cfg(team, "users")
    r3 = client.put("/api/config/users", json=users, headers=_hdr(team, **{"X-Config-Base": "stale"}))
    assert r3.status_code == 200
