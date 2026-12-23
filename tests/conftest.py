"""
Shared pytest fixtures for the Frazil Roadmap backend test suite.

Test isolation strategy
-----------------------
`server.py` keeps each team in its own SQLite DB under ``TENANTS_DIR`` and runs
``boot()`` at *import* time. To keep tests from ever touching real data, we point
``FRAZIL_TENANTS_DIR`` at a throwaway temp directory and pin ``TOKEN_SECRET``
*before* importing ``server`` (the env reads happen at module-import time).

Each test gets a fresh, uniquely-named team so state never leaks between tests.
Role-gating / business-logic tests mint tokens directly via ``server.create_token``
to avoid the login rate limiter; the login flow itself is exercised in test_auth.
"""
import os
import sys
import atexit
import shutil
import tempfile

# ── Isolate BEFORE importing server (env is read at import time) ───────────────
_TMP_TENANTS = tempfile.mkdtemp(prefix="frazil_test_tenants_")
os.environ["FRAZIL_TENANTS_DIR"] = _TMP_TENANTS
os.environ["TOKEN_SECRET"] = "test-secret-do-not-use-in-prod"
# Neutralise Jira so no test can make a network call.
os.environ["JIRA_EMAIL"] = ""
os.environ["JIRA_API_TOKEN"] = ""
# RELEASE-C M-1: the operator's per-Org Jira project list. Test Orgs have random names, so allow every Org every
# project here; tests of the list itself set server.JIRA_ORG_PROJECTS.
os.environ["JIRA_ORG_PROJECTS"] = "*:*"
# RELEASE-A (review P-3): no test may reach Amazon SES or S3. MAIL_FROM used to default to a real address, so
# a test that did not stub mail could send through this machine's AWS sign-in. With no From address
# mail_configured() is False, and with no AWS credentials any boto3 call fails before it leaves the machine.
os.environ["MAIL_FROM"] = ""
for _k in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
    os.environ.pop(_k, None)
os.environ["AWS_CONFIG_FILE"] = os.devnull
os.environ["AWS_SHARED_CREDENTIALS_FILE"] = os.devnull
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"

# Make the repo root importable (tests/ lives one level down).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

import server  # noqa: E402  (must come after the env setup above)

atexit.register(lambda: shutil.rmtree(_TMP_TENANTS, ignore_errors=True))


# ── SEC-STAGE1 S1: a minted token belongs to a user who exists ─────────────────
# require_auth reads the token holder's user record on every request: a user who does not exist is
# signed out and the STORED role wins over the token's. In production a token is only ever minted at
# sign-in, for a real user. Tests mint tokens directly for ad-hoc names ("editor1", "alice", ...), so this
# shim adds a missing user to the team (with the minted role) the moment a token is minted for them. A
# user who already exists is left exactly as stored - so a test minting "admin" with role "editor" still
# gets the stored admin role, which is the real behaviour.
import json as _json

_real_create_token = server.create_token


def _ensure_token_user(team_slug, username, role):
    if not os.path.exists(server.team_db_path(team_slug)):
        return                                     # no such team: nothing to register (cross-team tests)
    with server.db(team_slug) as c:
        row = c.execute("SELECT value FROM config WHERE key='users'").fetchone()
        users = _json.loads(row["value"]) if row else []
        if any(isinstance(u, dict) and u.get("username") == username for u in users):
            return
        users.append({"username": username, "role": role if role in server._VALID_ROLES else "viewer",
                      "password": ""})
        c.execute("INSERT INTO config(key,value) VALUES('users',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_json.dumps(users),))


def _create_token_for_existing_user(team_slug, username, role, gen=0):
    _ensure_token_user(team_slug, username, role)
    return _real_create_token(team_slug, username, role, gen)


server.create_token = _create_token_for_existing_user


# RELEASE-A H-1: a new Org no longer gets a shared default password (it gets a random one). The suite logs in as
# admin / frazil123, so a test Org created without a .init_password file keeps that password here. The real
# function stays reachable as server._get_init_password.__wrapped__.
_real_get_init_password = server._get_init_password


def _test_init_password(team_slug):
    if os.path.exists(os.path.join(server.TENANTS_DIR, team_slug, ".init_password")):
        return _real_get_init_password(team_slug)
    return "frazil123"


_test_init_password.__wrapped__ = _real_get_init_password
server._get_init_password = _test_init_password


@pytest.fixture(autouse=True)
def _no_real_email(monkeypatch):
    """RELEASE-A (review P-3): a test that turns mail on (mail_configured -> True) but forgets to stub the
    sender must fail loudly, not reach SES. Tests that stub send_email themselves override this."""
    def _blocked(*a, **k):
        raise RuntimeError("real email is blocked in tests - stub server.send_email")
    monkeypatch.setattr(server, "send_email", _blocked)
    monkeypatch.setattr(server, "send_email_attachment", _blocked)

_team_counter = {"n": 0}


@pytest.fixture(scope="session")
def client():
    """A TestClient bound to the FastAPI app (shared across the session)."""
    return TestClient(server.app)


# ── SEC-STAGE1 S5: Jira links must be in a mapped Jira project ──────────────────
# A new Jira link (link-issue, create-issue, an item save adding to jiraTickets) must be in one of the
# Org's mapped Jira projects. Test files that link made-up keys opt in with
# `pytestmark = pytest.mark.usefixtures("jira_mapped")`; everything else keeps the strict empty mapping.
JIRA_TEST_PROJECTS = ("FRAZ", "FRZ", "HS", "PROJ")


@pytest.fixture
def jira_mapped(team):
    """Map the Jira projects the Jira test files use (FRAZ, FRZ, HS, PROJ) for this test's team."""
    with server.db(team) as c:
        row = c.execute("SELECT value FROM config WHERE key='jiraProjectMapping'").fetchone()
        cur = _json.loads(row["value"]) if row else {}
        for k in JIRA_TEST_PROJECTS:
            if k not in cur.values():
                cur["_test_" + k] = k
        c.execute("INSERT INTO config(key,value) VALUES('jiraProjectMapping',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_json.dumps(cur),))
    return team


@pytest.fixture
def team():
    """Create a fresh, uniquely-named team and return its slug.

    The team's admin user is the default ``admin`` / ``frazil123``.
    Also resets the in-memory login rate limiter so per-test login attempts
    start from a clean slate (the limiter is keyed by client IP, shared across
    the TestClient).
    """
    _team_counter["n"] += 1
    slug = f"team{_team_counter['n']}"
    os.makedirs(os.path.join(server.TENANTS_DIR, slug), exist_ok=True)
    server.init_team_db(slug)
    server._rate.clear()
    return slug


def _headers(team_slug, username, role):
    token = server.create_token(team_slug, username, role)
    return {"Authorization": f"Bearer {token}", "X-Team": team_slug}


@pytest.fixture
def admin_headers(team):
    return _headers(team, "admin", "admin")


@pytest.fixture
def editor_headers(team):
    return _headers(team, "editor1", "editor")


@pytest.fixture
def viewer_headers(team):
    return _headers(team, "viewer1", "viewer")


@pytest.fixture
def contributor_headers(team):
    # Contributor "contrib1"; scope is assignee==contrib1 OR item.dev==their ownerFilter.
    # Tests that need pod scope seed the users config with contrib1's ownerFilter.
    return _headers(team, "contrib1", "contributor")


@pytest.fixture
def allow_statuses():
    """RELEASE-C (code review 2026-12-22 H-6): the server refuses a status that is not in the Org's list. Tests that
    switch on status flags (Blocked, Done...) or use "New" without listing the status add it with this."""
    def _add(team, *names):
        with server.db(team) as c:
            row = c.execute("SELECT value FROM config WHERE key='statuses'").fetchone()
            sts = _json.loads(row["value"]) if row else []
            sts += [n for n in names if n not in sts]
            c.execute("INSERT INTO config(key,value) VALUES('statuses',?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_json.dumps(sts),))
    return _add
