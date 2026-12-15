"""JIRA-REPORTER-PULL-1: a pulled item's reporter comes from the Jira issue's reporter.

Before this, the pull stamped whoever ran it ("jira-sync", or the admin who clicked) as the reporter. The
Jira reporter is matched to a Flow user through the Org's jiraAssigneeMap (accountId -> username), then by
email; anyone else keeps their Jira display name. A one-time backfill fixes items already pulled.
"""
import json

import server


def _cfg(team, key, val):
    with server.db(team) as c:
        c.execute("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(val)))


def _setup(team):
    _cfg(team, "users", [{"username": "admin", "role": "admin"},
                         {"username": "dan.hill", "role": "editor", "email": "Dan.Hill@frazil.com"},
                         {"username": "gopika", "role": "editor"}])
    _cfg(team, "jiraAssigneeMap", {"acc-gopika": "gopika"})
    _cfg(team, "jiraTypeMapping", {"Story": "Story"})


def test_mapping_order():
    amap, by_email = {"acc-1": "gopika"}, {"dan.hill@frazil.com": "dan.hill"}
    f = server._jira_reporter_to_flow
    assert f({"accountId": "acc-1", "displayName": "Gopika J", "emailAddress": "dan.hill@frazil.com"}, amap, by_email) == "gopika"
    assert f({"accountId": "acc-9", "displayName": "Dan", "emailAddress": "DAN.HILL@frazil.com"}, amap, by_email) == "dan.hill"
    assert f({"accountId": "acc-9", "displayName": "  Michelle   Curran "}, amap, by_email) == "Michelle Curran"
    assert f(None, amap, by_email) == "" and f({}, amap, by_email) == ""
    # Jira often hides the email: an UNAMBIGUOUS display-name match still finds the Flow user.
    users = [{"username": "jr.frisby", "firstName": "J.R.", "lastName": "Frisby"},
             {"username": "a1", "firstName": "Sam", "lastName": "Lee"}, {"username": "a2", "firstName": "Sam", "lastName": "Lee"}]
    assert f({"accountId": "z", "displayName": "J.R. Frisby"}, amap, by_email, users) == "jr.frisby"
    assert f({"accountId": "z", "displayName": "Sam Lee"}, amap, by_email, users) == "Sam Lee"   # ambiguous -> name


def test_pull_uses_the_jira_reporter_else_the_actor(team):
    _setup(team)
    ctx = server._pull_context(team)
    base = {"key": "FRAZ-1", "fields": {"summary": "S", "issuetype": {"name": "Story"}}}
    with_rep = {**base, "fields": {**base["fields"], "reporter": {"accountId": "acc-gopika", "displayName": "Gopika"}}}
    item, _ = server._construct_pull_item(with_rep, ctx, "jira-sync")
    assert item["reporter"] == "gopika"
    item, _ = server._construct_pull_item(base, ctx, "jira-sync")
    assert item["reporter"] == "jira-sync"                     # no reporter on the issue -> as before
    assert "reporter" in server._PULL_FETCH_FIELDS.split(",")


def _seed(team, pid, key, reporter, source="pull"):
    p = {"name": f"Item {pid}", "jiraTickets": [key], "reporter": reporter}
    if source:
        p["jiraSource"] = source
    with server.db(team) as c:
        c.execute("INSERT INTO projects(id, data) VALUES(?, ?)", (pid, json.dumps(p)))
        server._reindex_project(c, pid, p, "2026-01-01T00:00:00+00:00")

