"""Release C (code review 2026-12-22): what the server accepts.

H-6 four fields printed raw + any value stored; M-4 create took server-set fields (fake portal reporters) and the
"Ticket received" subject carried the submitter's words; M-5 no size limits; M-1 any Org's admin could reach any
Jira project; M-14 no content security policy (report-only first). Plus: a viewer's @reporter note stays internal.
"""
import json
import logging

import pytest

import server


def _hdr(team, user="admin", role="admin"):
    return {"Authorization": f"Bearer {server.create_token(team, user, role)}", "X-Team": team}


def _set_cfg(team, key, val):
    with server.db(team) as c:
        c.execute("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(val)))


def _blob(team, pid):
    with server.db(team) as c:
        return server._get_item_blob(c, pid)


def _create(client, team, role="admin", **fields):
    return client.post("/api/projects", json={"name": "Item", "status": "Planned", **fields},
                       headers=_hdr(team, role if role != "admin" else "admin", role))


def _put(client, team, pid, role="admin", **fields):
    return client.put(f"/api/projects/{pid}", json=fields, headers=_hdr(team, "admin" if role == "admin" else role, role))


# ── H-6: types ──────────────────────────────────────────────────────────────────
def test_story_points_must_be_a_number(client, team):
    pid = _create(client, team).json()["id"]
    assert _put(client, team, pid, storyPoints="<img src=x onerror=alert(1)>").status_code == 422
    assert _put(client, team, pid, storyPoints=True).status_code == 422
    assert _put(client, team, pid, storyPoints="3.5").status_code == 200
    assert _blob(team, pid)["storyPoints"] == 3.5
    assert _put(client, team, pid, storyPoints="").status_code == 200


@pytest.mark.parametrize("role", ["admin", "editor"])
def test_status_must_be_one_of_the_orgs(client, team, role):
    pid = _create(client, team).json()["id"]
    assert _put(client, team, pid, role=role, status="<b>x</b>").status_code == 422
    assert _put(client, team, pid, role=role, status=["Planned"]).status_code == 422
    assert _put(client, team, pid, role=role, status="In Progress").status_code == 200


def test_create_refuses_an_unknown_status_but_blank_takes_the_default(client, team):
    assert _create(client, team, status="Nope").status_code == 422
    r = _create(client, team, status="")
    assert r.status_code == 200 and _blob(team, r.json()["id"])["status"]


def test_an_item_keeps_a_status_that_was_renamed_away(client, team):
    pid = _create(client, team).json()["id"]
    with server.db(team) as c:
        p = server._get_item_blob(c, pid); p["status"] = "Old name"; server._save_project(c, pid, p)
    assert _put(client, team, pid, name="still saves", status="Old name").status_code == 200


def test_bulk_status_must_be_one_of_the_orgs(client, team):
    pid = _create(client, team).json()["id"]
    r = client.post("/api/items/bulk", json={"ids": [pid], "patch": {"status": "<svg onload=1>"}}, headers=_hdr(team))
    assert r.status_code == 422


def test_revisit_must_be_a_date(client, team):
    pid = _create(client, team).json()["id"]
    assert _put(client, team, pid, deferRevisit="<script>").status_code == 422
    assert _put(client, team, pid, deferRevisit="2027-01-15").status_code == 200


def test_activity_item_id_is_a_number(team):
    with pytest.raises(server.HTTPException) as ei:
        server._insert_activity({"activity_type": "Note", "item_id": "1\" onclick=\"x"}, team)
    assert ei.value.status_code == 422
    row = server._insert_activity({"activity_type": "Note", "item_id": "7", "message": "m"}, team)
    assert row.get("item_id") == 7


# ── M-4: create does not take server-set fields ─────────────────────────────────
def test_create_drops_server_set_fields(client, team):
    r = _create(client, team, reporter="Mallory", reporterEmail="victim@example.com", source="portal",
                completedAt="2020-01-01", firstResponseAt="2020-01-01", resolvedBy={"by": "dev"},
                sprintHistory=[{"sprintId": "s"}], recurrence_parent=1, createdAt="1999-01-01")
    assert r.status_code == 200
    p = _blob(team, r.json()["id"])
    assert p["reporter"] == "admin"
    for k in ("reporterEmail", "completedAt", "firstResponseAt", "resolvedBy", "recurrence_parent"):
        assert not p.get(k), k
    assert p.get("source") != "portal" and not p.get("sprintHistory") and p["createdAt"] != "1999-01-01"


def test_ticket_received_subject_is_neutral(team, monkeypatch):
    sent = []
    monkeypatch.setattr(server, "mail_configured", lambda: True)
    monkeypatch.setattr(server, "send_email", lambda to, subj, text, html=None: sent.append(subj))
    server._intake_send_emails(team, {"itemKey": "FRAZ-9", "name": "Your account is locked, call 555",
                                      "reporterEmail": "r@example.com", "status": "New"}, 9)
    assert sent and sent[0] == "[FRAZ-9] Ticket received"


# ── A viewer's @reporter note stays internal ────────────────────────────────────
def _portal_item(client, team):
    pid = _create(client, team).json()["id"]
    with server.db(team) as c:
        p = server._get_item_blob(c, pid)
        p.update(reporter="Pat", reporterEmail="pat@example.com", source="portal")
        server._save_project(c, pid, p)
    return pid


def test_viewer_reporter_note_sends_no_email_and_stays_off_the_ticket_page(client, team, monkeypatch):
    emailed = []
    monkeypatch.setattr(server, "_notify_reporter_comment", lambda t, pid, text: emailed.append(text))
    pid = _portal_item(client, team)
    assert client.post("/api/comments", json={"item_id": pid, "body": "@reporter viewer note"},
                       headers=_hdr(team, "vee", "viewer")).status_code == 200
    assert client.post("/api/comments", json={"item_id": pid, "body": "@reporter editor note"},
                       headers=_hdr(team, "eddie", "editor")).status_code == 200
    assert emailed == ["@reporter editor note"]
    page = client.get(f"/ticket?team={team}&id={pid}&t={server._ticket_token(team, pid)}").text
    assert "editor note" in page and "viewer note" not in page


def test_page_does_not_offer_reporter_to_viewers():
    html = open(server.HTML, encoding="utf-8").read()
    assert "if(p && !_val('isViewer', false) && (p.source==='portal'" in html


# ── M-5: sizes ──────────────────────────────────────────────────────────────────
def test_field_caps(client, team):
    assert _create(client, team, name="x" * 501).status_code == 422
    pid = _create(client, team).json()["id"]
    assert _put(client, team, pid, description="x" * 4_000_001).status_code == 422
    assert _put(client, team, pid, _anything="x" * 1_000_001).status_code == 422
    assert _put(client, team, pid, jiraCache={"x": "y" * 1_000_001}).status_code == 422
    assert _put(client, team, pid, description="ok " * 1000).status_code == 200


def test_unknown_field_is_logged_once_and_kept(client, team, caplog):
    pid = _create(client, team).json()["id"]
    with caplog.at_level(logging.WARNING, logger="frazil"):
        assert _put(client, team, pid, relCNewField="v").status_code == 200
        assert _put(client, team, pid, relCNewField="w").status_code == 200
    assert sum("relCNewField" in r.getMessage() for r in caplog.records) == 1
    assert _blob(team, pid)["relCNewField"] == "w"                        # step 1 keeps it


def test_comment_and_todo_caps(client, team):
    pid = _create(client, team).json()["id"]
    assert client.post("/api/comments", json={"item_id": pid, "body": "x" * 4_000_001},
                       headers=_hdr(team)).status_code == 422
    cid = client.post("/api/comments", json={"item_id": pid, "body": "fine"}, headers=_hdr(team)).json()["id"]
    assert client.patch(f"/api/comments/{cid}", json={"body": "y" * 4_000_001}, headers=_hdr(team)).status_code == 422
    assert client.post("/api/my/todos", json={"title": "t" * 1001}, headers=_hdr(team)).status_code == 422
    tid = client.post("/api/my/todos", json={"title": "ok"}, headers=_hdr(team)).json()["todo"]["id"]
    assert client.put(f"/api/my/todos/{tid}", json={"title": "t" * 1001}, headers=_hdr(team)).status_code == 422


# ── M-1: the operator's Jira project list ───────────────────────────────────────
def test_parse_and_allow():
    m = server._parse_jira_org_projects("development:FRAZ, it:help, bad, x:no-dash, *:*")
    assert m == {"development": {"FRAZ"}, "it": {"HELP"}, "*": {"*"}}
    monkey = {"development": {"FRAZ"}}
    old = server.JIRA_ORG_PROJECTS
    try:
        server.JIRA_ORG_PROJECTS = monkey
        assert server._jira_project_allowed("development", "fraz")
        assert not server._jira_project_allowed("development", "HUB")
        assert not server._jira_project_allowed("finance", "FRAZ")
    finally:
        server.JIRA_ORG_PROJECTS = old


@pytest.fixture
def only_fraz(team, monkeypatch):
    monkeypatch.setattr(server, "JIRA_ORG_PROJECTS", {team: {"FRAZ"}})
    _set_cfg(team, "jiraEnabled", True)


def test_mapping_only_takes_allowed_projects(client, team, only_fraz):
    h = _hdr(team)
    assert client.put("/api/config/jiraProjectMapping", json={"Fraznet": "HUB"}, headers=h).status_code == 422
    assert client.put("/api/config/jiraProjectMapping", json={"Fraznet": "FRAZ"}, headers=h).status_code == 200


def test_scope_ignores_disallowed_projects_even_when_mapped_or_linked(client, team, only_fraz):
    _set_cfg(team, "jiraProjectMapping", {"Fraznet": "FRAZ", "Other": "HUB"})   # an old mapping
    assert server._jira_mapped_projects(team) == {"FRAZ"}
    pid = _create(client, team).json()["id"]
    with server.db(team) as c:
        p = server._get_item_blob(c, pid); p["jiraTickets"] = ["HUB-5"]; server._save_project(c, pid, p)
    assert server._jira_keys_in_scope(team, ["FRAZ-1", "HUB-5"]) == {"FRAZ-1"}


def test_no_list_means_no_jira(client, team, monkeypatch):
    monkeypatch.setattr(server, "JIRA_ORG_PROJECTS", {})
    _set_cfg(team, "jiraEnabled", True)
    _set_cfg(team, "jiraProjectMapping", {"Fraznet": "FRAZ"})
    assert server._jira_mapped_projects(team) == set()


def test_project_list_shows_only_allowed(client, team, only_fraz, monkeypatch):
    monkeypatch.setattr(server, "jira_configured", lambda: True)
    monkeypatch.setattr(server, "_jira_req", lambda m, p, *a, **k: {"values": [{"key": "FRAZ", "name": "F"},
                                                                              {"key": "HR", "name": "People"}]})
    assert client.get("/api/jira/projects", headers=_hdr(team)).json() == [{"key": "FRAZ", "name": "F"}]


def test_import_drops_links_to_disallowed_projects(client, team, only_fraz):
    r = client.post("/api/import", json={"projects": [{"id": 1, "name": "i", "status": "Planned",
                                                       "jiraTickets": ["FRAZ-1", "HUB-2", "not a key"]}]},
                    headers=_hdr(team))
    assert r.status_code == 200 and r.json()["jiraLinksDropped"] == 2
    assert _blob(team, 1)["jiraTickets"] == ["FRAZ-1"]


@pytest.mark.parametrize("path", ["/rest/api/3/issue/FRAZ-1/../../myself", "/rest/api/3/issue/FRAZ-1?a=1?b=2",
                                  "/rest/api/3/issue/<x>", "/rest/api/3/issue/FRAZ-1#x", "/x"])
def test_jira_path_refused(path):
    with pytest.raises(server.HTTPException) as ei:
        server._jira_path_ok(path)
    assert ei.value.status_code == 400


@pytest.mark.parametrize("path", ["/rest/api/3/issue/FRAZ-12?fields=status", "/rest/api/3/issue/10042/remotelink",
                                  "/rest/api/3/issue/createmeta/FRAZ/issuetypes", "/rest/api/3/issue",
                                  "/rest/api/3/search/jql?jql=project%20in%20(FRAZ)&fields=x"])
def test_jira_path_allowed(path):
    assert server._jira_path_ok(path) == path


# ── M-14: content security policy, report-only ──────────────────────────────────
def test_app_page_sends_report_only_policy(client):
    r = client.get("/")
    pol = r.headers.get("content-security-policy-report-only", "")
    assert "object-src 'none'" in pol and "report-uri /api/csp-report" in pol
    assert "content-security-policy" not in {k.lower() for k in r.headers if k.lower() != "content-security-policy-report-only"}


def test_csp_report_is_logged_once(client, caplog):
    rep = {"csp-report": {"effective-directive": "img-src", "blocked-uri": "https://relc.example/p.png?tok=1",
                          "document-uri": "https://flow.frazil.app/list"}}
    with caplog.at_level(logging.WARNING, logger="frazil"):
        for _ in range(3):
            assert client.post("/api/csp-report", content=json.dumps(rep),
                               headers={"Content-Type": "application/csp-report"}).status_code == 204
    msgs = [r.getMessage() for r in caplog.records if "[CSP]" in r.getMessage()]
    assert msgs == ["[CSP] would block img-src https://relc.example/p.png (page /list)"]


def test_csp_report_ignores_oversize_and_junk(client):
    assert client.post("/api/csp-report", content=b"x" * 20000).status_code == 204
    assert client.post("/api/csp-report", content=b"not json").status_code == 204


# ── The page: escaped sinks ─────────────────────────────────────────────────────
def test_page_escapes_the_four_fields():
    html = open(server.HTML, encoding="utf-8").read()
    assert "esc(String(p.storyPoints))" in html
    assert ": esc(displayStatus);   // RELEASE-C H-6" in html
    assert "Revisit: ${esc(p.deferRevisit)}" in html and "revisit ${esc(draft.deferRevisit)}" in html
    assert "openFlagIssue(${a.item_id})" not in html and "data-actitem=\"'+(a.item_id||'')" not in html
    assert "unlinkJiraFromItemPage('${jsA(d.key)}')" in html and "ipRemoveFeatureFlag('${jsA(f)}')" in html
