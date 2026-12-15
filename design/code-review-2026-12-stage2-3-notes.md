# Review request: Stages 2 + 3 of the 2026-12 code review

For the reviewing agent. This is a **review-only** request: please read the code and report findings. Do not
change code, commit, merge or deploy. Flow's owner (J.R.) is holding the deploy until your review comes back.

- Plan these stages come from: `design/code-review-2026-12.md` (Stage 2 = lost edits, Stage 3 = dead code).
- Project rules: `CLAUDE.md` (read "Working conventions" first). Two files ship: `server.py`, `roadmap.html`.
- Base: `main` at `8cb8de9` (6.62.88, live). Not bumped, not deployed.

| Branch | Commits | What |
|---|---|---|
| `stage2-lost-edits` | `c7c8924`, `a8d6c11`, `76938b8` | Stage 2 (D1-D6 + two small extras) |
| `stage3-dead-code` | `f61543f`, `34a4f1b`, `a704f79`, this note | Stage 3, built ON TOP of Stage 2 |

Diff to review: `git diff main..stage2-lost-edits` then `git diff stage2-lost-edits..stage3-dead-code`.
Tests: `pytest` (system python 3.13; the venv lacks `cryptography`). The final "N passed" line does not print on
this machine; trust the exit code. New file: `tests/test_stage2_lost_edits.py` (20 tests).

---

## Stage 2 - edits that could be lost

### D1. Read-modify-write under the write lock (the biggest change)

**Problem.** `db()` used SQLite's default deferred transaction, so the write lock was taken at the first write,
not the first read. Two requests could both read version 1 and both write, and the second silently undid the
first. Reproduced on the old code by the new tests: a checklist tick was lost, a sign-out-everywhere was undone by
an admin's Users save, and two spawns of one recurring item made two successors.

**Change.**
- `db(team, immediate=True)` runs `BEGIN IMMEDIATE` straight after connecting (`server.py`, `def db`). The default
  is unchanged (deferred).
- Every `with db(...)` block whose first read comes before its first write, with no `BEGIN IMMEDIATE` of its own,
  now passes `immediate=True`. Found with an AST scan, not by hand. That is 64 blocks, including:
  - `update_project`: the 409 check and the SERVER_OWNED restore now happen under the lock;
  - checklist tick and shape, attachments add/delete, links, CC, resolved-by, reporter;
  - comments add/edit/delete, todos, activities;
  - bulk edit, transfer, notifications;
  - the Jira write-backs and sprint membership;
  - `_sso_match`, avatar, topbar, reset-with-token, sso welcome/unlink;
  - `commit_planning_session`.
- Left alone: the boot migrations, and `_points_estimate_catchup` (which has its own `BEGIN` and is removed in Stage 3).
- Places that read in one connection and wrote in another now do both in one locked block:
  - **Users-array writers:** `change_own_password`, `admin_change_user_password`, `signout_user_everywhere`,
    `force_change_password`, and login's plaintext auto-hash. The login path re-reads the list and changes only
    that user's password, and only if it is still the old plaintext. **bcrypt now runs before the lock.**
  - **`set_config("users")`:** `_guard_users_write` has a new optional `c`. The check and the write happen on the
    same locked connection, so the server-owned fields it restores (`tokenGen`, `ssoAt`, `entraOid`...) are the
    current ones.
  - **`spawn_recurrence`:** the "successor already exists" check is repeated under the lock before inserting.
  - **`_do_sync_children` re-parent:** re-reads the row under the lock and sets only `parent` / `recurrence_parent`.
  - **`seed_jira_assignee_map`:** re-reads the map under the lock; entries saved during the Jira call win.
  - **`_mirror_sprints`:** re-reads the Flow-owned sprints under the lock. The Agile fetch takes seconds. The
    one-Active backstop is re-checked on the fresh list.
- Not converted:
  - planning-session draft/discard/lock routes (a Stage 4 retirement candidate);
  - `_jira_backfill_release_dates`, `_jira_refresh_pulled` and `jira_pull_sync`'s earlier reads. Their write
    blocks already re-read under the lock.

**Please check:**
1. **Deadlocks.** A block holding the lock must not WRITE through a second `db()` connection: that write waits on
   our own lock and fails after the 5s busy_timeout. I checked transitively that every helper called inside an
   immediate block which opens its own connection only reads (`_jira_check_added_links`, `_validate_departments`,
   `_cfg_val`, `_is_terminal`, `_assignment_warnings`, `_guard_users_write` with `c=None`). An independent pass
   would help, especially for `write_audit` / `_notify*` reached indirectly.
2. **No network or bcrypt inside an immediate block.** In particular, `create_jira_issue`'s link-back moved into
   the new helper `_jira_link_new_key`.
3. **Python sqlite3 transaction handling.** Python 3.13 with the legacy `isolation_level=""`: after an explicit
   `BEGIN IMMEDIATE`, Python sees `in_transaction` and does not issue another BEGIN. A `return` or `raise` inside
   the block commits or rolls back through the context manager. There are no mid-block `commit()` calls (grepped).
4. **Lock hold times.** Loops over many items now hold the lock for the whole loop:
   - `_jira_refresh_pulled`, `_sync_sprint_membership` and `_jira_backfill_release_dates` hold it for the loop's
     length;
   - bulk edit holds it for its whole loop.

   These loops do not call Jira.

### D2. One bad Org DB no longer stops every Org

- `boot()` starts each Org inside `_boot_one`. A failure is logged and recorded in the new module dict
  `BOOT_FAILED`; the other Orgs still start. Before, one unreadable DB raised at import, so gunicorn never came up.
- The `--sync-jira` timer loop (`run_jira_sync`) now skips an Org whose config it can't read.
- `BOOT_FAILED` is not exposed on any route, on purpose (no Org names on public endpoints).

### D3. Bulk edit follows the single-save rules

- **New `_item_save_rules(c, pid, old, merged, cfg, username, now_ts, owner_explicit)`**, extracted from
  `update_project` with no behaviour change there. It covers: the Blocked binding (clears `preBlockStatus` /
  `blockedReason` / `blockedNote`), assignee resolved to a username, Team follows the assignee,
  `completedAt` / `firstResponseAt`, and the SLA clock plus its history rows.
- **`bulk_update_items` now:**
  - applies the editor status rules (`_enforce_editor_status`) per item;
  - runs `_item_save_rules`;
  - after the commit, runs the hooks a single save runs: watchers `watch_status`, the portal/email reporter
    "complete"/"deferred" email, auto-clear of the open Blocked flag, and one `_rollup_sync_safe` at the end.
- **Refused items** are skipped and named in a new response field `skippedWhy: [{key, why}]` (`skipped` is kept).
  The List toast (`listBulkApply`, roadmap.html) now names them. Before, it said "Updated N" and dropped them
  silently.
- **Behaviour change:** an editor can no longer bulk-set Released, and a bulk move out of Blocked now clears the
  Blocked fields. `tests/test_block_reason.py` recorded the old gap on purpose and was updated to the new
  behaviour.
- **Not applied in bulk** (single-save only): CHECKLIST-RETYPE-1 (Type is not a bulk field), the Jira
  feature-flag pull on release, and AssetHub service events. Please say if any of these should apply.

### D4. Recurring items are released by the server

- **Removed** the AUTO-RELEASE loop from `runAutoNotifications` (roadmap.html). It ran on every page load in
  every open tab, as whoever had Flow open.
- **New `_auto_release_recurring(team, today_iso=None)`, `run_recurring_release()` and `_recur_release_day()`**,
  placed after `spawn_recurrence`. They use the same rule as the client: due date reached, and a Saturday/Sunday
  due date counts from the following Monday (Mountain Time). For each item, under the lock, they:
  1. set the Org's Released status and `releaseDate = due`;
  2. run `_item_save_rules` and audit the change as `System`;
  3. notify watchers;
  4. call `spawn_recurrence`.

  Idempotent: a released item is terminal, and the spawn returns the existing successor.
- **Called from the `--sync-jira` CLI branch** before `run_jira_sync`. That is every 5 minutes, for every Org,
  with or without Jira.
- **Please check:**
  - Prod needs the `roadmap-jira-sync` systemd timer active. It is, per JIRA-SERVER-SYNC-1; I'll confirm on
    deploy.
  - The client used to push `{...p, status, releaseDate}` through `update_project`, which also did the Jira
    feature-flag pull. The server version does not do that pull.
  - `_enforce_editor_status`'s exception ("an editor may release an overdue recurring item", which existed for the
    browser auto-release) is now unneeded but was kept, so a tab still open from before the deploy doesn't 403.
    Remove it in a later release?

### D5. JSON import keeps ids, one transaction

- **Ids are kept.** `bulk_import` inserts each item under its own id: `_insert_project` gained an optional `pid`.
  Items without a valid id get new numbers after the kept ones. An id repeated in the file returns 422 before
  anything changes.
- **One transaction.** The users check, the delete, every insert and every config key now commit together
  (`db(team, immediate=True)`). Before, each config key was its own transaction after the items.
- **Index rows.** Search-index and department-index rows of items that are not in the file are removed. Comments,
  activities and similar rows are kept, as before. With ids kept, they reattach to the same items.
- **Please check** that a restore from a different Org's export is acceptable: its comments would attach by id.
  The import is an admin-only destructive reload, as before.

### D6. "Create Jira issue" is safe to retry

- **Marker.** Every issue Flow creates for an item carries the Jira issue property `flow.item = {team, item}`
  (`payload["properties"]`).
- **Check before creating.** `_jira_find_flow_created(project, team, item)` runs this JQL:

  ```
  project = "X" AND created >= -30m
  ```

  with `properties=flow.item`. The project key is regex-checked first. If an earlier, timed-out attempt already
  made the issue, it is linked (`_jira_link_new_key`) and returned with `reused: true` instead of a second issue
  being made. A failed lookup never blocks the create.
- **Client.** It no longer appends a key the item already has, and shows a "was already created by an earlier
  try" toast.
- **Please check:**
  - That `POST /rest/api/3/issue` accepts `properties` and that `/search/jql` returns them for
    `properties=flow.item`. This is Atlassian-documented, but it is **not tested against real Jira**; the tests
    mock `_jira_req`.
  - Trade-off: a person who deliberately creates a second issue for the same item in the same project within 30
    minutes gets the first one back.

### Small extras (from the plan's "Others")

- Indexes `idx_comments_item` and `idx_activities_item`, created in `init_team_db`.
- `_check_rate_limit` updates its dict under a `threading.Lock`.
- Still open: rollup sync under the lock, serial bulk Jira sync, `--sync-jira` re-running boot work, size caps on
  stored text, timers double-sending after downtime.

---

## Stage 3 - dead code (no intended user-visible change)

### Client (roadmap.html, about 310 lines)

Each of these was grep-verified: the name appears only at its own definition, with no string or `onclick` use.
- `openItemPageFromModal`, `updateMyAccountBtn`, `_listResetColOrder`, `kpiCard`, `openItemPageModal`,
  `fetchJiraStatusesForPage`
- `runManualPullSyncAll`, `runManualPullNow`, `runBackgroundJiraSync`
- `_sprintFilterActive`, `_sprintScopable`, `_projDot`, `var LOGO`, `_writeToDisk`
- the delay-reason no-ops `startEditDelay` / `saveEditDelay` / `deleteDelayReason` and their two empty listeners
- the release plan-ahead leftovers: `openReleasePicker`, `markReleased`, `_releaseMoveThenShip`, `reopenRelease`,
  and the `data-reladd` / `data-relremove` wiring in the release detail. Nothing renders that markup any more.
- `isParkedStatus`, which only those used.

A scan for functions left with no references after the cut found nothing else.

`tests/test_planning_jira_search.py::test_release_pane_search_matches_jira_key` was deleted. It asserted the search
box inside `openReleasePicker`, which nothing could open any more. The backlog half of that feature is still
tested.

### Server (server.py, about 175 lines)

- `POST /api/jira/sync-status/{pid}`: a legacy alias of the per-item pull, with no caller.
- `POST /api/projects/{pid}/sync-children-status`: no caller. `spawn_recurrence` runs the same child sync itself.
- One-time backfills that already ran:
  - `_jira_backfill_pull_reporters` and its route `/api/jira/backfill-pull-reporters` (191 items, 2026-11-16);
  - `_jira_backfill_story_points` and `_points_estimate_catchup` (both already uncalled).

  Their tests were dropped.
- `resolve_team`: unused.
- Section headers now name what sits under them (`init_team_db`, `/api/all`, the item-page Jira card).
  RELEASE-DATE-1 is no longer labelled "one-time", since it runs on every sync.

### Kept on purpose (the plan had listed these)

- **The startup migrations.** `_migrate_passwords` is NOT dead: a new Org's admin is seeded with a plaintext
  password that it hashes. The others also seed new Orgs.
- **`/api/jira/pull-all` and `/api/jira/pull-now`.** These are the two steps of the server's sync job (functions
  used by `run_jira_sync`). Nothing in the page calls the routes any more; they were kept for manual use.
  Remove them?
- **`pull-candidates` and `pull-plan`.** The only dry run of a Jira pull, and covered by tests.
- **`/api/capacity-overrides/effective`** and its helpers. They belong to Team Calendar and go with Stage 4.
- **The AC one-time clean-ups `_ac_clear_*`.** They go with Stage 4's Activity Center item.
- **About 38 "unused" CSS selectors.** Not removed: class names built at runtime make a static check unreliable.

**Please check:**
- That nothing reaches a removed function by a computed name (`_call('name')`, `window[name]`, an inline
  `onclick`).
- That `tests/test_item_composer.py::test_6399a_*` still asserts what matters. It now expects 7 team-change
  reload guards, down from 9.

---

## Verification done

- **Full pytest on `stage2-lost-edits`:** one failure, the Blocked boundary test described under D3. Fixed in
  `a8d6c11`. Final runs: see "Test runs" below.
- **Old code check.** The new Stage 2 tests were run against `main` in a separate worktree: 18 of 20 fail there,
  including the three real races.
- **Syntax.** `server.py` parses with `ast`, and all 4 inline `<script>` blocks pass `--check` on both branches.
- **Local browser check.** Headless Edge against a seeded local server running the Stage 3 code (which includes
  Stage 2), as admin and as editor:
  - List, Planning (Releases), item page, Admin > Jira, Gantt and Kanban loaded with no errors.
  - An editor's bulk "Released" on 6 items reported "Updated 0 items. Skipped 6: ... (Editors cannot set the
    status to "Released" - ask an admin to release it)".
- **Not checked live:** D6 against real Jira; D4 on the prod timer; the D1 races under the real two gunicorn
  workers (the tests use threads).

## Test runs

- `stage2-lost-edits` @ `76938b8`: full suite, exit 0, about 2,093 tests (2,073 before + 20 new).
- `stage3-dead-code` @ `a704f79`: full suite, exit 0, about 2,088 tests. That is 5 fewer: 4 tests of removed
  backfills and 1 of the removed picker search.
- The first full run on each branch had one failure, and both are fixed and explained above: the Blocked boundary
  test (D3) and the removed picker's search test (Stage 3).
