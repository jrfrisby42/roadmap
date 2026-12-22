"""Release A (code review 2026-12-22): the public portal can no longer mint a sign-in token, and the ticket page
no longer hands out the reporter's private all-tickets link.

H-1: one signing function (_sign) signs sign-in tokens AND the portal's links. The my-tickets token signs
"reporter:" + email, and the email check let colons through, so the signature for the address
"a@b.c:admin:9999999999" was also a valid sign-in token for an Org called "reporter". The server never checked
that the Org existed, db() created its folder on first touch, and a failed user lookup kept the token's role.
H-2: /ticket printed the reporter's all-tickets link to anyone holding the ticket's own link.
"""
import base64
import json
import os
import time

import pytest

import server


def _forged(payload):
    """A token whose signature was produced by one of the portal's link signers."""
    sig = server._sign(payload)
    return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()


def _expose_portal(client, admin_headers):
    for k, v in (("statuses", ["New", "In Progress", "Released"]), ("statusIsDefault", {"New": True}),
                 ("types", [{"name": "Bug"}]), ("intakeEnabled", True)):
        assert client.put(f"/api/config/{k}", json=v, headers=admin_headers).status_code == 200


# ── H-1: the forged session ─────────────────────────────────────────────────────
@pytest.mark.parametrize("email", ["a@b.c:admin:9999999999", "a@b.c:admin:9999999999:0"])
def test_my_tickets_signature_is_not_a_session(client, email):
    # The my-tickets token for this "email" is exactly _sign("reporter:" + email).
    tok = _forged("reporter:" + email)
    sig = base64.urlsafe_b64decode(tok).decode().rsplit(":", 1)[1]
    assert sig == server._reporter_list_token(email)          # the portal hands this exact signature out
    r = client.get("/api/all", headers={"Authorization": f"Bearer {tok}", "X-Team": "reporter"})
    assert r.status_code == 401
    assert not os.path.exists(os.path.join(server.TENANTS_DIR, "reporter"))   # nothing was created


def test_password_link_signature_is_not_a_session(client, team):
    # A reset link signs "reset:<team>:<user>:<expiry>:<bind>"; parsed as a session its Org is "reset".
    payload = f"reset:{team}:admin:{int(time.time()) + 3600}:1234"
    r = client.get("/api/all", headers={"Authorization": f"Bearer {_forged(payload)}"})
    assert r.status_code == 401
    assert not os.path.exists(os.path.join(server.TENANTS_DIR, "reset"))


def test_token_for_an_org_that_does_not_exist_is_refused(client):
    tok = server.create_token("ghostorg", "admin", "admin")        # correctly signed, Org never created
    r = client.get("/api/all", headers={"Authorization": f"Bearer {tok}", "X-Team": "ghostorg"})
    assert r.status_code == 401
    assert not os.path.exists(os.path.join(server.TENANTS_DIR, "ghostorg"))


def test_legacy_four_field_token_is_refused(client, team):
    payload = f"{team}:admin:admin:{int(time.time()) + 3600}"
    r = client.get("/api/all", headers={"Authorization": f"Bearer {_forged(payload)}", "X-Team": team})
    assert r.status_code == 401


def test_real_token_still_works(client, team, admin_headers):
    assert client.get("/api/all", headers=admin_headers).status_code == 200


def test_org_with_no_schema_is_signed_out(client):
    # A folder with an empty database (as --new-team leaves it before first use) has no users: signed out,
    # not "keep the token's role".
    d = os.path.join(server.TENANTS_DIR, "emptyorg")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "roadmap.db"), "wb").close()
    assert server._auth_user_record("emptyorg", "admin") is None
    payload = f"emptyorg:admin:admin:{int(time.time()) + 3600}:0"
    r = client.get("/api/all", headers={"Authorization": f"Bearer {_forged(payload)}", "X-Team": "emptyorg"})
    assert r.status_code == 401


def test_db_never_creates_an_org_folder():
    for name in ("nosuchorg", "../escape", ""):
        with pytest.raises(Exception):
            with server.db(name) as c:
                c.execute("SELECT 1")
    assert not os.path.exists(os.path.join(server.TENANTS_DIR, "nosuchorg"))
    assert not os.path.exists(os.path.join(os.path.dirname(server.TENANTS_DIR), "escape"))


@pytest.mark.parametrize("name", sorted(server._RESERVED_ORG_NAMES))
def test_reserved_names_are_never_orgs(name):
    if name.isalnum():
        os.makedirs(os.path.join(server.TENANTS_DIR, name), exist_ok=True)
    assert not server.valid_team(name)
    assert not server._org_exists(name)


def test_new_org_has_no_shared_default_password():
    real = server._get_init_password.__wrapped__
    d = os.path.join(server.TENANTS_DIR, "freshorg")
    os.makedirs(d, exist_ok=True)
    a, b = real("freshorg"), real("freshorg")
    assert a != "frazil123" and a != b and len(a) >= 16


# ── H-1: the email check ────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["a@b.c:admin:9999999999", "a b@c.com", "a@b", "a@@b.com", "a@b.c/x", "<a@b.com>"])
def test_portal_refuses_odd_addresses(client, team, admin_headers, bad):
    _expose_portal(client, admin_headers)
    server._rate.clear()
    r = client.post(f"/api/intake/{team}", json={"title": "x", "email": bad})
    assert r.status_code == 422
    assert client.post("/api/intake-track", json={"email": bad}).status_code == 422


@pytest.mark.parametrize("good", ["a@b.com", "first.last+tag@sub.example.co.uk", "o'brien@x.io", "A_B-c@x-y.org"])
def test_ordinary_addresses_still_accepted(good):
    assert server._EMAIL_RE.match(good)
    assert server._valid_email(good)


# ── H-2: the ticket page ────────────────────────────────────────────────────────
def test_ticket_page_does_not_hand_out_the_all_tickets_link(client, team, admin_headers):
    _expose_portal(client, admin_headers)
    server._rate.clear()
    pid = client.post(f"/api/intake/{team}", json={"title": "Mine", "email": "victim@b.com"}).json()["id"]
    r = client.get(f"/ticket?team={team}&id={pid}&t={server._ticket_token(team, pid)}")
    assert r.status_code == 200
    assert server._reporter_list_token("victim@b.com") not in r.text           # no private token on the page
    assert "/my-tickets?email=victim%40b.com" in r.text                          # the landing, which emails it
    landing = client.get("/my-tickets?email=victim%40b.com")
    assert landing.status_code == 200 and "Email me my tickets link" in landing.text


def test_emailed_my_tickets_link_still_works(client, team, admin_headers):
    # Links already in reporters' mailboxes keep working: the my-tickets token itself did not change.
    _expose_portal(client, admin_headers)
    server._rate.clear()
    client.post(f"/api/intake/{team}", json={"title": "Listed", "email": "rep@b.com"})
    r = client.get(server._my_tickets_url("rep@b.com").replace(server.APP_BASE_URL, ""))
    assert r.status_code == 200 and "Listed" in r.text


# ── intake-track: bot check ─────────────────────────────────────────────────────
def test_intake_track_needs_turnstile_when_configured(client, monkeypatch):
    monkeypatch.setattr(server, "TURNSTILE_SITE_KEY", "site")
    monkeypatch.setattr(server, "TURNSTILE_SECRET_KEY", "secret")
    monkeypatch.setattr(server, "_verify_turnstile", lambda tok, ip="": tok == "good")
    sent = []
    monkeypatch.setattr(server, "mail_configured", lambda: True)
    monkeypatch.setattr(server, "send_email", lambda to, subj, text, html=None: sent.append(to))
    server._rate.clear()
    assert client.post("/api/intake-track", json={"email": "a@b.com"}).status_code == 422
    assert client.post("/api/intake-track", json={"email": "a@b.com", "turnstileToken": "bad"}).status_code == 422
    assert sent == []
    assert client.post("/api/intake-track", json={"email": "a@b.com", "turnstileToken": "good"}).status_code == 200
    assert sent == ["a@b.com"]
    page = client.get("/my-tickets").text
    assert 'class="cf-turnstile"' in page and "turnstileToken" in page


def test_intake_track_without_turnstile_keys_still_works(client, monkeypatch):
    monkeypatch.setattr(server, "TURNSTILE_SITE_KEY", "")
    monkeypatch.setattr(server, "TURNSTILE_SECRET_KEY", "")
    server._rate.clear()
    assert client.post("/api/intake-track", json={"email": "a@b.com"}).status_code == 200
    assert 'class="cf-turnstile"' not in client.get("/my-tickets").text      # no widget without keys


def test_report_page_track_box_hands_off_to_my_tickets(client):
    page = client.get("/report").text
    assert "location.href='/my-tickets?email='" in page
    assert "fetch('/api/intake-track'" not in page


# ── P-3: tests cannot send real email ───────────────────────────────────────────
def test_suite_cannot_reach_ses():
    assert server.MAIL_FROM == ""
    assert not server.mail_configured()
    with pytest.raises(RuntimeError):
        server.send_email("x@example.com", "s", "t")
