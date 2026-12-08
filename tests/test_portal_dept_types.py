"""PORTAL-DEPT-TYPES-1 + PORTAL-QUESTIONS-1: portal Types limited to Departments, and per-Type portal questions.

`intakeTypeDepartments` ({type: [department]}) keeps a Type off the portal until the reporter picks one of those
Departments (IT: Onboarding / Offboarding for Human Resources). The Department is self-chosen, so this sorts
request types; the server still refuses a limited Type posted without its Department. A Type's
`portalQuestions` are asked on the form and their answers become a labelled block at the top of the
description.
"""
import json
import pathlib

import server

HTML = (pathlib.Path(__file__).resolve().parent.parent / "roadmap.html").read_text(encoding="utf-8", errors="replace")

HR = "Human Resources"
QUESTIONS = [
    {"id": "q1", "label": "Employee name", "kind": "text", "required": True},
    {"id": "q2", "label": "Start date", "kind": "date", "required": True, "help": "First day in the office"},
    {"id": "q3", "label": "Location", "kind": "pick", "options": ["Salt Lake", "Remote"]},
    {"id": "q4", "label": "Needs a laptop", "kind": "yesno"},
    {"id": "q5", "label": "Notes", "kind": "long"},
]


def _set(client, admin_headers, key, value):
    r = client.put(f"/api/config/{key}", json=value, headers=admin_headers)
    assert r.status_code == 200, (key, r.text)


def _setup(client, admin_headers, offered=("Task", "Onboarding", "Offboarding"), limits=None, questions=QUESTIONS):
    _set(client, admin_headers, "statuses", ["New", "Done"])
    _set(client, admin_headers, "statusIsDefault", {"New": True})
    _set(client, admin_headers, "types", [{"name": "Task"}, {"name": "Onboarding", "portalQuestions": questions},
                                          {"name": "Offboarding"}, {"name": "Project"}])
    _set(client, admin_headers, "products", [{"name": "IT - Support"}])
    _set(client, admin_headers, "departments", ["Finance", HR])
    _set(client, admin_headers, "intakeEnabled", True)
    _set(client, admin_headers, "intakeTypes", list(offered))
    _set(client, admin_headers, "intakeTypeDepartments",
         {"Onboarding": [HR], "Offboarding": [HR]} if limits is None else limits)


def _post(client, team, ttype, dept="", answers=None, desc="please help"):
    server._rate.clear()
    body = {"title": "New hire", "description": desc, "email": "r@example.com", "name": "Pat",
            "type": ttype, "product": "IT - Support", "department": dept}
    if answers is not None:
        body["answers"] = answers
    return client.post(f"/api/intake/{team}", json=body)


def _blob(team, pid):
    with server.db(team) as c:
        return json.loads(c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()["data"])


GOOD = {"q1": "Jane Doe", "q2": "2026-12-01"}


# ── registration ─────────────────────────────────────────────────────────────
def test_config_key_is_registered_admin_only_and_returned(client, admin_headers, editor_headers):
    assert "intakeTypeDepartments" in server.VALID_KEYS
    assert client.get("/api/all", headers=admin_headers).json()["intakeTypeDepartments"] == {}
    assert client.put("/api/config/intakeTypeDepartments", json={"Task": [HR]}, headers=editor_headers).status_code == 403
    _set(client, admin_headers, "intakeTypeDepartments", {"Task": [HR]})
    assert client.get("/api/all", headers=admin_headers).json()["intakeTypeDepartments"] == {"Task": [HR]}


# ── Types by department ──────────────────────────────────────────────────────
def test_portal_config_keeps_department_types_off_the_everyone_list(client, team, admin_headers):
    _setup(client, admin_headers)
    d = client.get(f"/api/intake/config/{team}").json()
    assert d["types"] == ["Task"]
    assert d["deptTypes"] == {HR: ["Onboarding", "Offboarding"]}
    assert [q["id"] for q in d["questions"]["Onboarding"]] == ["q1", "q2", "q3", "q4", "q5"]
    assert "Task" not in d["questions"]


def test_limited_type_is_refused_without_its_department(client, team, admin_headers):
    _setup(client, admin_headers)
    assert _post(client, team, "Offboarding").status_code == 422
    assert _post(client, team, "Offboarding", dept="Finance").status_code == 422
    r = _post(client, team, "Offboarding", dept=HR)
    assert r.status_code == 200, r.text
    p = _blob(team, r.json()["id"])
    assert p["type"] == "Offboarding" and p["departments"] == [HR]


def test_everyone_types_still_work_with_or_without_a_department(client, team, admin_headers):
    _setup(client, admin_headers)
    assert _post(client, team, "Task").status_code == 200
    assert _post(client, team, "Task", dept=HR).status_code == 200
    assert _post(client, team, "Project", dept=HR).status_code == 422      # not ticked for the portal at all


def test_empty_intake_types_means_all_but_the_limited_ones(client, team, admin_headers):
    _setup(client, admin_headers, offered=())
    d = client.get(f"/api/intake/config/{team}").json()
    assert d["types"] == ["Task", "Project"]
    assert d["deptTypes"] == {HR: ["Onboarding", "Offboarding"]}


def test_stale_department_name_hides_the_type_from_everyone(client, team, admin_headers):
    _setup(client, admin_headers, limits={"Onboarding": ["People Ops"]})
    d = client.get(f"/api/intake/config/{team}").json()
    assert "Onboarding" not in d["types"] and d["deptTypes"] == {}
    assert _post(client, team, "Onboarding", answers=GOOD).status_code == 422
    assert _post(client, team, "Onboarding", dept="People Ops", answers=GOOD).status_code == 422


def test_every_type_limited_and_no_department_still_refuses_a_limited_type(client, team, admin_headers):
    _setup(client, admin_headers, offered=("Onboarding",), limits={"Onboarding": [HR]})
    assert client.get(f"/api/intake/config/{team}").json()["types"] == []
    assert _post(client, team, "Onboarding", answers=GOOD).status_code == 422


# ── questions ────────────────────────────────────────────────────────────────
def test_answers_go_at_the_top_of_the_description(client, team, admin_headers):
    _setup(client, admin_headers)
    r = _post(client, team, "Onboarding", dept=HR, desc="line one\nline <b>two</b>",
              answers={"q1": "Jane <script>x</script>Doe", "q2": "2026-12-01", "q3": "Remote", "q4": "yes",
                       "q5": "a\nb", "zz": "ignored"})
    assert r.status_code == 200, r.text
    d = _blob(team, r.json()["id"])["description"]
    assert d == ("<p><strong>Employee name:</strong> Jane x Doe</p>"
                 "<p><strong>Start date:</strong> Dec 1, 2026</p>"
                 "<p><strong>Location:</strong> Remote</p>"
                 "<p><strong>Needs a laptop:</strong> Yes</p>"
                 "<p><strong>Notes:</strong> a<br>b</p>"
                 "<p>line one<br>line  two </p>")   # tags become spaces, as today


def test_unanswered_optional_questions_are_left_out(client, team, admin_headers):
    _setup(client, admin_headers)
    r = _post(client, team, "Onboarding", dept=HR, desc="", answers=GOOD)
    d = _blob(team, r.json()["id"])["description"]
    assert d == "<p><strong>Employee name:</strong> Jane Doe</p><p><strong>Start date:</strong> Dec 1, 2026</p>"


def test_required_bad_date_and_bad_choice_are_refused_and_create_nothing(client, team, admin_headers):
    _setup(client, admin_headers)
    with server.db(team) as c:
        before = c.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    r = _post(client, team, "Onboarding", dept=HR, answers={"q2": "2026-12-01"})
    assert r.status_code == 422 and "Employee name" in r.json()["detail"]
    assert _post(client, team, "Onboarding", dept=HR, answers={"q1": "J", "q2": "next week"}).status_code == 422
    assert _post(client, team, "Onboarding", dept=HR, answers=dict(GOOD, q3="Moon")).status_code == 422
    assert _post(client, team, "Onboarding", dept=HR).status_code == 422          # no answers at all
    with server.db(team) as c:
        assert c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == before


def test_a_type_without_questions_keeps_todays_description(client, team, admin_headers):
    _setup(client, admin_headers)
    r = _post(client, team, "Task", desc="it broke\nagain", answers={"q1": "ignored"})
    assert _blob(team, r.json()["id"])["description"] == "it broke<br>again"


def test_question_cleaning():
    raw = [{"id": "a", "label": "Pick", "kind": "pick", "options": []},       # pick with no choices: dropped
           {"id": "", "label": "No id"},                                       # no id: dropped
           {"id": "b", "label": "Odd kind", "kind": "html"},                   # unknown kind -> short text
           "junk"]
    orig = server._cfg_val
    server._cfg_val = lambda team, key, d: [{"name": "T", "portalQuestions": raw}] if key == "types" else d
    try:
        out = server._intake_type_questions("x", "T")
    finally:
        server._cfg_val = orig
    assert out == [{"id": "b", "label": "Odd kind", "kind": "text", "required": False, "help": ""}]


# ── client ───────────────────────────────────────────────────────────────────
def test_portal_page_puts_department_first_and_sends_answers():
    page = server._INTAKE_PAGE
    assert page.index('id="deptWrap"') < page.index('id="type"')
    assert page.index('id="title"') < page.index('id="qWrap"') < page.index('id="desc"')
    assert "$('#dept').addEventListener('change',renderTypes);" in page
    assert "answers:answers," in page


def test_admin_surfaces():
    assert "let intakeTypeDepartments = {};" in HTML
    assert "saveConfig('intakeTypeDepartments', intakeTypeDepartments);" in HTML
    assert "_pqMount(pqHost, t.portalQuestions);" in HTML
    assert "pqHost._pqList());" in HTML
    assert "types[i].portalQuestions = qs" in HTML
