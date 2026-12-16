# Code Review - 2026-12-14 (6.62.87) - weak points + overbuild audit

Read-only review of `server.py` (17,438 lines, 194 routes) and `roadmap.html`
(38,497 lines), run as five parallel lenses: server security, server reliability,
frontend security, server overbuild, client overbuild. Line numbers are as of
6.62.87. Verdicts: **verified** = traced to code by hand in the review session;
**reported** = a review lens traced it, not independently re-traced.

The July review's HIGHs (T1-T3) and the 4.13.x security batch have NOT regressed.

Plan (agreed 2026-12-14): Stage 1 security -> Stage 2 lost edits -> Stage 3 dead
code -> Stage 4 retire unused features, one per release. Each stage is its own
branch + release, J.R. greenlights each deploy.

---

## Stage 1 - security

Built on branch `security-stage1` (2026-12-14), not yet deployed. Also folded in: `/audit`
now goes through `require_auth`; the two Jira debug routes (`search-raw`, `children`) were deleted
with S6. Behaviour change to tell admins: a non-primary admin can no longer change another
admin's email or role (only the primary admin can). Tests: `tests/test_sec_stage1.py` (39; 33 fail
on the old code); `conftest.py` now registers a missing user when a test mints a token.

- [x] **S1. Role comes from the token, never the user record (verified).**
  `require_role` checks `auth["role"]` from the token; sliding renewal re-mints that
  role (server.py ~702); `_is_user_revoked` returns False and `_user_token_gen`
  returns 0 for a user who no longer exists. A demoted admin who uses Flow every few
  days stays admin forever; a deleted user keeps working. Fix: one user-record read
  in `require_auth`; missing user = 401; stored role wins; renew with stored role.
- [x] **S2. Password changes don't end other sessions (reported).** None of self
  change, admin change, reset link, forced change, or a users-PUT password edit bumps
  `tokenGen`. A stolen token survives a reset. Fix: bump `tokenGen` on every password
  write; hand the caller a fresh token when it is their own password.
- [x] **S3. Primary-admin takeover via email (verified).** `set_config` users restores
  the primary admin's password/role/revokedAt for a non-primary caller but not its
  email (server.py ~7186). Change the email -> Forgot password -> own the account.
  Same for any other admin's email, and via Microsoft sign-in linking by email.
  Demote-then-reset bypasses the "only primary changes another admin's password" rule.
  `/api/import` writes `users` verbatim (no guards at all); `/api/export` hands any
  admin every bcrypt hash. Fix: protect other admins' email + role for non-primary
  callers; route import's `users` through the same guards; strip hashes from export.
- [x] **S4. Stored XSS via description (verified).** `descToPlainText`
  (roadmap.html ~13966) parses the raw description with `innerHTML` on a detached
  `<div>`; `<img onerror>` still fires (confirmed in Chrome). Fires on the List
  Description column (default on), CSV export, `htmlToADF` (~21870) and the
  description checkbox tick (~35836). Writers: contributors (description is
  contributor-editable) and editors via a direct PUT. Fix: parse in an inert document.
- [x] **S5. Jira proxy: JQL injection + no Org scoping (verified).**
  `/api/jira/tickets` joins request strings into JQL, any role (server.py ~10364).
  `GET/PUT /api/jira/issue/{key}`, transition, comment, `DELETE` and `search-raw`
  don't check the issue belongs to the caller's Org. One Jira service account serves
  every Org. Fix: validate keys; refuse when the Org has Jira off; writes only on
  issues linked to the Org's items.
- [x] **S6. `/api/admin/reset-password` (verified).** No callers. Inert unless
  `RESET_SECRET` is set; if set, an unthrottled `!=` compare that resets the admin to
  `frazil123`. Fix: delete it.
- [x] **S7. Open redirect after Microsoft sign-in (reported).** `_sso_safe_ret`
  accepts `/\t/evil.example`; the client `location.replace`s it. Fix: refuse control
  characters and backslashes.
- [x] **S8. CDN scripts without integrity (reported).** DOMPurify (jsDelivr) and
  html2canvas (cdnjs) load with no `integrity`. Fix: SRI on both. Tiptap via esm.sh
  can't take SRI without self-hosting (deferred).

Review follow-up (2026-12-15), fixed on the same branch:
- [x] **S5 bypass.** Linking an issue put it in scope, and link-issue / item saves took
  any key, so an editor could link `HR-9` and then read or edit it. J.R.'s rule: a new
  link (link-issue, create-issue, an item save adding to `jiraTickets`) must be in a
  mapped Jira project; older links stay. The client checks the key before linking too.
- [x] **S3 bypass.** A non-primary admin could remove another admin and add them back
  with a new email/password. Now only the primary admin can remove or rename another admin.
- [x] **Renames (USER-RENAME-1).** A Users-form rename read as a new user plus a
  deletion: the person lost their password, Microsoft link and session generation, and
  (after S1) was signed out with a confusing message. The form now sends `_renamedFrom`;
  the server keeps the record's server-owned fields, applies the admin rules, audits
  `user:rename`, and a self-rename gets a token for the new name.
- [x] **Delete order.** Item delete now deletes the linked Jira issues first, while the
  link still puts them in scope, and the toast names any that failed.
- [ ] Left for later: the conftest shim also wraps the server's own `create_token` calls
  (tests should seed users through a helper instead).

Also reported, not in Stage 1 (later or backlog):
- Portal confirmation email can mail any address (`/api/intake/{team}` with empty
  `intakeDomains`, `/api/intake-track`): needs Turnstile on intake-track + a
  per-recipient cap.
- `SYS_STATUS_USERS` matches a username in any Org (pair it with the Org).
- `/audit` cookie check skips revocation/tokenGen/current role.
- Login throttle is per IP, per worker, in memory; 6-char password minimum;
  `mustChangePassword` not enforced server-side.
- One signing key for every token type, no type tag on auth tokens; `db()` creates
  a tenant dir on demand.
- Item-page attachment 50 MB cap still advisory (open since July); S3 keys not
  prefixed by Org.
- Microsoft sign-in links on any address claim, not just the Company's domains.
- `jiraCache` is client-writable (not in `SERVER_OWNED_FIELDS`) and rendered as an
  href with no scheme check + a JS-string `onclick` (roadmap.html ~21958-21984).
- 409 "Override" re-PUTs the whole stale blob (reverts others' fields).
- `openProjectModal` adds input/focus/document listeners on every open, never removed.
- DOMPurify config keeps any https `img src` (tracking pixels in comments) and all
  `data-*` attributes.
- CSV exports don't neutralise leading `= + - @`.
- AssetHub `web_url` used as href with no scheme check.

## Stage 2 - lost edits / data integrity

Built on branch `stage2-lost-edits` (2026-12-15), not yet deployed - held for an outside review. Tests: `tests/test_stage2_lost_edits.py` (20; 18 fail on the old code, including the three real races).
Outside review (2026-12-15): 4 fixes + 1 decision + 5 should-fix, all done in `29378d0` (`tests/test_stage2_review_fixes.py`, 27); a bulk close emails no reporter (J.R.). Round 2 is in `design/code-review-2026-12-stage2-3-notes.md`.

- [x] **D1. `db()` reads outside the write lock (verified).** Deferred isolation; the
  SELECT runs before any transaction, the lock is taken at the first UPDATE. ~15 of
  48 `_save_project` sites take `BEGIN IMMEDIATE`. Lost-update cases: checklist tick
  (also leaves indexed columns stale), parallel attachment records, users-array
  rewrites (a Microsoft re-check can undo a revoke/sign-out-everywhere), recurrence
  spawn (two successors), `update_project` 409 check-then-act + stale
  `SERVER_OWNED_FIELDS` restore, reporter edit, `firstResponseAt` on comment.
  Fix: `db(team, immediate=True)` on read-modify-write paths, or `json_set`.
  Done: 64 locked blocks; the split read/write users-array writers, recurrence spawn, Jira re-parent,
  assignee-map seed and sprint mirror read + write under one lock. Planning-session draft/lock routes left
  (Stage 4 candidate).
- [x] **D2. One bad tenant DB stops every Org (verified).** `boot()` calls
  `init_team_db` per tenant with no try/except.
- [x] **D3. Bulk edit skips `update_project` rules.** Editor can bulk-set Released;
  no `completedAt`/`firstResponseAt`/SLA/rollup/notifications; assignee not resolved.
- [x] **D4. Recurring items are released by the browser (verified).**
  roadmap.html ~13629 auto-releases overdue recurring items and spawns the next
  cycle on every page load, from every open tab. Move to the server sync timer.
- [x] **D5. JSON import renumbers every item**, breaking parent/requires, comments,
  watchers, attachments, baselines; config written in separate transactions.
- [x] **D6. "Create Jira issue" has no idempotency**; a timeout + retry makes a second
  issue that autolink can't match.
- [x] Also done: indexes on `comments(item_id)` / `activities(item_id)`; the rate limiter dict has a lock.
- [ ] Others (open): rollup sync parses the whole Org under the write lock on every
  status/date save; bulk Jira sync is serial and swallows errors; the 5-minute
  `--sync-jira` CLI re-runs all import-time boot work; no size caps on stored text;
  digest/exec-deck timers can double-send after downtime.
- Test gaps: only two tests exercise real concurrency.

## Stage 3 - dead code (no user impact, ~1,000 lines)

Built on branch `stage3-dead-code` (on top of Stage 2, 2026-12-15), not yet deployed: ~306 client lines and ~175 server lines removed. Kept, on purpose: the startup migrations (`_migrate_passwords` hashes the plaintext password a NEW Org's admin is seeded with; the others seed new Orgs too); `/api/jira/pull-all` + `pull-now` (the two steps of the server sync job, handy by hand); `pull-candidates` + `pull-plan` (the only dry run of a Jira pull, tested); `/api/capacity-overrides/effective` + `get_effective_capacity` (Team Calendar, goes with Stage 4); the AC one-time clean-ups `_ac_clear_*` (go with Stage 4's Activity Center retirement). ARCHITECTURE.md was already correct about bcrypt + 7-day sliding tokens.

Client (all grep-verified, name appears only at its definition):
`openItemPageFromModal`, `updateMyAccountBtn`, `_listResetColOrder`, `kpiCard`,
`openItemPageModal`, `fetchJiraStatusesForPage`, `runManualPullSyncAll`,
`runManualPullNow`, `runBackgroundJiraSync`, `_sprintFilterActive`, `_sprintScopable`,
`_projDot`, `var LOGO`, `_writeToDisk`; release plan-ahead leftovers `markReleased`,
`_releaseMoveThenShip`, `reopenRelease`, `openReleasePicker` + the `data-reladd`
/`data-relremove` wiring (~155 lines); legacy delay-reason no-ops (~11250); ~38 unused
CSS selectors (~50 lines).

Server: routes with no caller - `/api/jira/search-raw`, `/api/jira/children/{key}`,
`/api/jira/sync-status/{pid}`, `/api/jira/pull-candidates`, `/api/jira/pull-plan`,
`/api/jira/pull-all`, `/api/jira/pull-now` (live button uses `/sync-now`; keep the
functions), `/api/capacity-overrides/effective` + `get_effective_capacity` +
`_assignment_impact_for`, `/api/projects/{pid}/sync-children-status`; one-time
`_jira_backfill_story_points`, `_points_estimate_catchup`,
`_jira_backfill_pull_reporters` (already run). Boot migrations already applied in
every Org (confirm first): `_migrate_passwords`, legacy `roadmap.db` copy,
technology-team compat, `_migrate_sprint_snapshots`, `_migrate_maintenance_flag`.

Also: fix misleading section headers (e.g. "KANBAN-AGE-1" holds `init_team_db`,
"HANG-PROBE-1" holds `/api/all`, "JIRA PULL SYNC ENGINE" is the item-page Jira card);
RELEASE-DATE-1 is labelled one-time but runs on every sync; refresh ARCHITECTURE.md
(says salted SHA-256 + 24h tokens; it is bcrypt + 7 days sliding) and NAVIGATION.md.

## Stage 4 - retire unused features (one per release)

Usage: Oct 30 - Nov 16 census (item page 52%, List 27%, Kanban 11%, Gantt 4%,
Planning/Dashboard/Reports/Calendar ~0).

| Order | Feature | ~Lines (client + server) | Notes |
|---|---|---|---|
| 1 | Planning sessions + classic planning board / release wizard | ~2,300 + ~630 | last used 2026-06-12; 41 tests go |
| 2 | Team Calendar + assignments + maintenance duty | ~1,900 + ~320 | 0 assignments ever; loaded on every boot |
| 3 | What-if scenarios | ~600 | 15 guards in shared code |
| 4 | Dashboard + capacity heat-map; Reports | ~550; ~760 | ask the dev team first |
| 5 | Planning Plan + Sprints tabs, readiness modals | ~1,000 | keep sprint DATA (Gantt band, backstop, LATE-1) |
| 6 | Activity Center automatic alerts | ~300 | keep person-raised flags; needs D4 first |

Hold (redesigns, after Stage 4): capacity conflict engine (~1,400 lines,
`parallelResources` on 2/363 items), one notification dispatcher (8 channels today),
one sanitizer allowlist + one `esc()`, one config-read helper (69 inline SELECTs),
one ADF reader, exec deck + digest renderers out of server.py into `tools/`.

Keep: item page, List, Kanban, Tiptap, Releases/Shipped/notes, Team Board, To-dos,
Admin, SLA, portal, mobile, Jira push/pull/sprint mirror, Gantt core, baselines,
resolved-by. AssetHub, typed links, transfer and the User Manual: usage unmeasured.
