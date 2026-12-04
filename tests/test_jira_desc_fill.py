"""JIRA-DESC-FILL-1: the pulled-item refresh fills a BLANK Flow description from Jira, never replaces one.

FRZ-1390: the Story was created in Jira at 14:16, pulled at 14:17 with no description, and described at 14:26;
the create-time snapshot stayed blank for good. Pure, Jira mocked."""
import server

STATUSES = ["New", "In Progress", "Released"]
CTX = {"status_eff": {"In Dev": "In Progress"}, "pods": [], "assignee_map": {}, "released": {"Released"},
       "terminal": {"Released": True}}
ADF = {"type": "doc", "version": 1, "content": [
    {"type": "paragraph", "content": [{"type": "text", "text": "Check the IoT <devices> daily"}]}]}


def _iss(desc):
    f = {"status": {"name": "In Dev"}, "issuetype": {"name": "Story"}, "project": {"key": "FRAZ"}}
    if desc is not None:
        f["description"] = desc
    return {"key": "FRAZ-1", "fields": f}


def test_blank_description_is_filled_from_jira_and_escaped():
    cur = {"status": "In Progress", "description": ""}
    chg = server._refresh_one_pulled(cur, _iss(ADF), CTX, STATUSES)
    assert "description" in chg and chg["description"][0] == ""
    assert cur["description"] == "<p>Check the IoT &lt;devices&gt; daily</p>"      # safe: text escaped


def test_empty_markup_counts_as_blank():
    cur = {"status": "In Progress", "description": "<p><br></p>"}
    server._refresh_one_pulled(cur, _iss(ADF), CTX, STATUSES)
    assert "IoT" in cur["description"]


def test_a_flow_description_is_never_replaced():
    cur = {"status": "In Progress", "description": "<p>Written in Flow</p>"}
    chg = server._refresh_one_pulled(cur, _iss(ADF), CTX, STATUSES)
    assert "description" not in chg and cur["description"] == "<p>Written in Flow</p>"


def test_no_jira_description_changes_nothing():
    cur = {"status": "In Progress", "description": ""}
    assert server._refresh_one_pulled(cur, _iss(None), CTX, STATUSES) == {}
    assert cur["description"] == ""


def test_description_is_a_refresh_field():
    assert "description" in server._PULL_REFRESH_FIELDS
