# CLAUDE.md

This file gives Claude Code the context it needs to be useful immediately. Read it before touching code. See `ARCHITECTURE.md` for deep references, `DEPLOYMENT.md` for production operations, and `INTAKE-PORTAL.md` for the public ticket portal's deep-link (prefill) parameters + testing guide.

---

## What this project is

**Frazil Roadmap** (now branded **Frazil Flow**) is an internal, multi-tenant team roadmap / Gantt / Kanban / planning tool. It is live in production at `https://flow.frazil.app` (running on EC2; the legacy `https://roadmap.frazil.app` 301-redirects to it via Caddy). Current version is **6.62.96** as of 2026-12-24 (set in both `server.py` `APP_VERSION` and `roadmap.html` `const APP_VERSION`; those two lines are the source of truth).

The whole app is **two files**:

- `server.py` — FastAPI + SQLite backend (~17,400 lines)
- `roadmap.html` — entire frontend: HTML, CSS, and JS in one file (~38,500 lines)

No build step. No bundler. No npm. The HTML file is served directly by FastAPI at `/`. This is intentional — it keeps deploy to a single `scp` of two files.

**The "Flow" shell is now the primary UI, served at root (`/`).** It began in 4.0.0 as an opt-in `/beta/*` left-rail surface alongside the classic top-bar UI, then was **promoted to the default at root in 4.8.0** (URL cleanup in 4.8.1; legacy `/beta/*` now **301-redirects** to the equivalent root path). The classic top-bar UI still exists but is now **opt-in via `?classic=1`**. See **"The Flow shell"** section below before touching it.

---

## The Flow shell (read before editing it)

The Flow shell is an **additive** left-rail UI built on top of the original app. It is **one** appended `<script>` + `<style id="frzBetaStyle">` block at the end of `roadmap.html`, plus a handful of additive routes/endpoints in `server.py`. (Historical naming: the code, CSS class `.frz-beta`, and `frzBeta*` identifiers all date from when it lived at `/beta` — they were kept on the root promotion to avoid a churny rename.)

**Activation (current, post-4.8.0):** Flow is the **default** UI. `boot()` (roadmap.html ~`async function boot()`) activates the shell at root and normalizes URLs — legacy `/beta/*` → root (the server also 301s), bare `?item=ID` → `/item/ID`. The classic top-bar UI is **opt-in via `?classic=1`** (also left alone for `?pwtoken=` set-password links). When the shell mounts it tags `<body>` with **`.frz-beta-active`**; the classic root (no `?classic=1`, so no `.frz-beta-active`) is left untouched. Many runtime branches still key off `document.body.classList.contains('frz-beta-active')` to decide Flow-vs-classic behavior.

**CLASSIC IS UNLINKED AND UNSUPPORTED (policy, CLASSIC-SUNSET-1).** The "Switch to classic UI" menu entry was removed deliberately - the Flow shell is the standard UI, and classic (`?classic=1`) is reachable only by typing the query string or an old bookmark. Read this before touching shared markup:
1. **New work does not need to accommodate classic.** If a shared component (the List, the Gantt, the item page) styles or behaves correctly only in the shell, that is acceptable - degrade classic rather than engineering around it. Two recent stages paid this tax needlessly: LIST-SCROLL-1 could not use `--frz-*` tokens on the List scrollbar proxy (shared markup, tokens don't resolve outside `.frz-beta`), and SCROLL-CARET-1 had to unscope `.frz-chip-caret` + add a `var(--frz-text-muted, var(--muted))` fallback because 5 of 7 caret sites were classic-reachable. Both were correct, both existed only because classic does. Stop doing that.
2. **Do not deliberately break it.** It is the fallback if the shell fails to mount (classic is script block B, the shell is block C - a parse error isolated to the shell block would spare classic; a `boot()` runtime failure may not). Incidental degradation from shell-first work is fine; going out of your way to break classic is not.
3. **It is not verified on deploy.** Assume it may already be degraded in ways nobody has noticed (health baseline lives in the CLASSIC-SUNSET-1 deliverable / this session's report).
4. **Removal is a future dedicated stage, not a drive-by.** Removing it means unscoping the classic-only subset of the `.frz-beta` rules (NOT all of them - most `.frz-beta` scoping also isolates shell styles from the reused production views WITHIN the shell, and survives classic's removal) and untangling the `#frzContent` re-parent coupling. Do not begin it unprompted.

**Hard rules (these were agreed and enforced across the whole build):**
- Additive only — do **not** change production routes, components, styles, or behavior. The shell reuses the five production views by **re-parenting their DOM containers** into `#frzContent` and **wrapping** global render functions (`window.openItemPage`, `window.renderKanban`, `window.renderPlanningBoard`), never by editing the views' own code.
- All shell CSS is scoped under a single root class **`.frz-beta`**; no `!important`. The one exception is the `@mention` typeahead menu (`.frz-mention-menu`), which is appended to `<body>` (above the shell) so it is intentionally unscoped.
- Accent is **`#0059A9`** (`--frz-accent`). **Zero indigo** — the production `--accent` is indigo; reused item-page markup is de-indigo'd at runtime by `_debrandItem()`. Item **status & priority badge colors are the production colors, untouched.**
- The shell reaches production globals from its own (second) classic script via helpers near the top of the beta module: **`_call(name, ...args)`** (invoke a global fn), **`_val(name, dflt)`** (read a top-level `let`/`const` via `eval`), **`_g(name)`**. Top-level `let`/`const` from the first script ARE visible to the second script's `eval` (shared global lexical scope) — this is how `_val('projects')`, `_val('_listSelected')`, etc. work.

**Routing** (`navigate`/`routeFromLocation`/`syncURL` in the beta module), all at **root**: `/{gantt|kanban|list|planning|dashboard|my-home}`, `/item/:id` (deep-linkable item page), `/my-home/{assigned|recent|watching}` (My Home sub-tabs), `/planning` (= Releases, the first + default tab since PLAN-TABS-1) and `/planning/{sprints|plan}` (planning sub-tabs, shown Releases, Sprints, Plan), `?board=` (kanban board scope), `?project=` (project scope). URLs are the state. Legacy redirects: `/beta/*` → root (server-side 301 + client-side normalize); `/my-work` → `/my-home` (client-side, Stage 5 absorbed My Work into My Home).

**Features shipped in the shell (4.0.0 → 4.3.1) — the foundational set:**
- **Custom Kanban boards** — config key `boards`; per-board columns→statuses mapping with a drop-status; column ↑/↓ reorder.
- **Planning rework** — tabbed Plan / Sprints / Releases. Sprints (config key `sprints`) with a readiness modal; Releases (config key `releases`) with progress bars.
- **Ranked statuses + readiness floor** — `STATUS_META` in `roadmap.html` is the **single source of truth** for status rank + terminal-ness (Released is the only terminal status; Inactive is a non-terminal parking lot with no main-flow rank). Helpers `statusRank`/`isTermStatus`/`needsFloorPromotion`. Release progress + sprint completion read terminal-ness from here. (This is the beta-side ranking; the production status-flag config maps from rule 3 still apply.)
- **Multi-sprint history** — `p.sprintHistory = [{sprintId, addedAt, outcome}]`; reconstructed from the activity log for legacy items (`_parseSprintActivities`).
- **My Work** (4.0.0; superseded — see **My Home** below) — was a rail entry at `/beta/my-work` showing the current user's non-terminal items. Stage 5 (see post-4.3.1 list) absorbed it into **My Home** (`/my-home`); the old route now redirects.
- **Notifications + @mentions + watchers** — bell/inbox in the top bar; `@` typeahead in comments + the description (works in both the classic input and the Tiptap editor — see Rich-text editor); Watch/Unwatch on the item page. **Server-generated** (see below).
- **Rich-text editor (Tiptap) — Description + Comments + threads (4.2.0–4.3.1).** Description and the comment composer are a Tiptap/ProseMirror editor; comments support single-level reply threads. See the dedicated **"Rich-text editor"** section below before touching it.
- **Tabbed Settings** — rail Settings opens a tabbed panel; tab 1 is the **relocated** My Account content; Notifications + Admin tabs are stubs (Admin opens the existing Admin panel).
- **List multi-select → release linking** — "Add to release" in the list bulk bar; links each selected row via the shared `linkItemToRelease(p, rid)` (the same one the item-page Release field uses).
- **Attachments (S3) — DONE (KMS unblocked mid-June 2026; Jira sync 4.9.11–4.9.12).** Presign/upload/list/delete endpoints + item-page Attachments UI + inline images are live. Direct presigned PUT to S3 (`frazil-flow-attachments`, us-west-2, SigV4, **SSE-KMS** via a dedicated key, 50 MB max, private + Block Public Access). Inline editor images reuse the same pipeline (stored as `<img data-att-key>`, src resolved at render). Phase C (4.9.11–4.9.12) added **auto-sync of item attachments to the primary Jira ticket** (`POST /api/items/{pid}/attachments/sync-jira` → `sync_attachments_to_jira`).

**Shipped post-4.3.1 (4.4.0 → 4.9.26) — what the foundational list above predates:**
- **List detail panel (4.4.0–4.5.1)** — clicking a List row opens a side detail panel (interactive: comments + status), `?panel=` deep-link/cold-load restore, responsive overlay; Kanban card → modal; rich Notes in the item modal (`#frzModalNotes`).
- **Filter-travels + URL scoping (4.6.0–4.7.0)** — filters persist across views (chip parity), project carried in the URL (`?project=`), view-aware UI.
- **Rebrand + root promotion (4.7.x–4.8.2)** — "Roadmap" → **"Frazil Flow"**; **Flow promoted to default UI at `/`** (4.8.0), `/beta` → root URL cleanup (4.8.1), legacy `/beta/*` redirect flipped 302 → **301** (4.8.2).
- **Domain cutover (4.9.0)** — production moved `roadmap.frazil.app` → **`flow.frazil.app`** (Caddy 301s the old domain; `APP_BASE_URL`/`CORS_ORIGINS` updated).
- **PWA rebrand (4.9.1–4.9.3)** — new f-mark icons + `theme_color` → Flow accent.
- **Rich-text Jira sync, Phase C (4.9.4–4.9.12)** — Description toolbar polish; Jira description capture → formatting-preserving push (basic subset; rich blocks local-only); **auto-sync attachments to Jira**.
- **Release planning (4.9.13–4.9.26)** — add/remove items on the Releases tab, post-release lock, **release notes** (generate/edit/store/copy + dirty-guard), per-type icons, release deep-link (`?release=`), Jira-independent feature-flag links.
- **My Home (Stage 5)** — personal landing at `/my-home` that **absorbed My Work**; three tabs: **Assigned to me** (assignee == current user, non-terminal, sorted priority → due → name, reusing `_listRowHtml`), **Recent** (backed by `GET /api/my/recent`), **Watching** (backed by `GET /api/my/watching`). Rail entry navigates here; `/my-work` redirects in.
- **List columns (4.9.22–4.9.26)** — model-driven List render; user-reorderable columns (↑/↓ in the Columns picker, persisted per-user via `frazil_beta_listorder_<user>`); added Project/Description columns; Gantt inline legend; CSV export follows display order.
- **List filter-aware pills + resizable columns (4.10.1)** — rail count pills reflect the active filter; Name/Description are drag-resizable (widths per-user in `frazil_beta_listwidths_<user>`). ⚠ **KNOWN DEFERRED BUG:** the PROJECTS count pills only *approximate* assignee/`q` filters (inert until Assignee is used) — full writeup + fix in `design/flow-road-off-jira.md` item #10.

**Shipped 4.10.0 → 6.62.x (the lists above predate them):**
- **Public intake portal (Tier 2)** — unauthenticated ticket submission at `/report`, token-gated status pages (`/ticket`), and a cross-team reporter list (`/my-tickets`). Server-rendered in `server.py`; config keys `intakeEnabled/Types/Projects/NotifyEmail/Domains/ProjectEmails`, Cloudflare Turnstile, SES emails. **Full guide in `INTAKE-PORTAL.md`.** Terminology: reporter-facing says "ticket", internal says "Item" (see rule below).
- **Departments (4.28–4.30, COMPLETE)** — admin-managed per-team departments with per-dept color + notify emails (config key **`departmentMeta`**). Dept-notify emails fire on portal submit (deduped vs reporter/team), and a **no-login department queue** lives on `/my-tickets?team=&dept=` (gated to the email's dept membership; anti-enumeration 404). Plan: `design/department-feature-plan.md`.
- **Portal ticket readability (4.31)** — reporter **descriptions store as safe HTML** (`html.escape(text).replace("\n","<br>")`) so line breaks persist through the app's `innerHTML`/Tiptap round-trip and show in emails. Public pages/emails render the description **as-is** (don't re-escape). Portal **status pills mirror the logged-in badge** via `_status_color`/`_status_cls` (replicates `statusCls`: 7 flags in priority order + positional fallback; returns the exact `.s-*` swatch). Portal pages carry `/favicon.png`.
- **Mobile companion UI (4.10.0, extended 4.32.x)** — phone-only (`@media (max-width:640px)`), desktop-inert. Bottom tab bar + FAB; **item taps open the item PAGE, not a modal** (guarded in `openProjectModal` + the List panel interceptor; New Item stays a sheet); the left menu is a **full-screen scrolling page** with an X to close. ⚠ **CSS gotcha:** the full-screen rail rule must match the specificity of the `.frz-narrow` drawer rule (~L15714) or the rail stays a 232px drawer under the scrim. New Item modal fields stack via `.form-grid{grid-template-columns:1fr}`.

> **Current version is 6.62.96** as of 2026-12-24 (keep `server.py APP_VERSION` and `roadmap.html const APP_VERSION` in sync; bump both on every deploy).

**New `server.py` surface (all additive):**
- Shared config-backed endpoints (any authed user): `GET/PUT /api/boards`, `/api/sprints`, `/api/releases` (config keys, NOT `VALID_KEYS`).
- Notifications/watchers: `GET /api/notifications`, `POST /api/notifications/read`, `GET /api/items/{id}/watchers`, `POST /api/items/{id}/watch` / `/unwatch`. Two new per-team tables: **`notifications`** (private per-user inbox) and **`watchers`** (kept OUT of the item blob, which `update_project` replaces wholesale). Both `CREATE TABLE IF NOT EXISTS` in `init_team_db`.
- Attachments (live): `POST /api/items/{id}/attachments/presign`, `POST /api/items/{id}/attachments`, `GET …/attachments`, `DELETE …/attachments/{attId}`, plus `POST /api/items/{id}/attachments/sync-jira` (`sync_attachments_to_jira`).
- **Notification generation is server-side**, hooked into `add_comment`, `update_project`, `create_project`, `commit_planning_session`, and `jira_pull_sync`. Every hook runs **after** the primary write commits and is wrapped best-effort (a notification failure can never fail/roll back the mutation). Self-notifications are suppressed; bulk Jira sync (`jira_pull_all`) sets `_suppressNotify` to avoid a backfill burst.
- **Rich-text editor + comment threads (server side):** config flag **`richTextEditor`** (bool, default ON, in `VALID_KEYS` + `init_team_db` defaults + `_migrate_config_keys` presence-only seed + `get_all` returns the bool) — the master switch for the Tiptap editor. **`comments.parent_id`** (idempotent `ALTER TABLE` in `init_team_db`; NULL = top-level): `add_comment` accepts `parent_id` and **normalizes reply-to-reply to the thread root** (single level guaranteed); `_notify_on_comment` notifies the parent comment's author on a reply (new `"reply"` notification type, self-suppressed); `delete_comment` **cascade-deletes replies**. Comment bodies store sanitized rich HTML (`add_comment` stores verbatim — sanitization is client-side on save; mention notifications still resolve because the mention chip carries the literal `@name`).
- **Item checklists (CHECKLIST-1):** `p.checklist` = `[{id, text, done, by?, at?}]`, kept OUT of the description and never synced to Jira. Server-owned (`SERVER_OWNED_FIELDS`; on `RECURRENCE_INHERITED` and reset to unticked by `spawn_recurrence`). Written ONLY by `POST /api/items/{pid}/checklist/{sid}/check` (tick; admin/editor/contributor-in-scope) and `PUT /api/items/{pid}/checklist` (shape; admin/editor); `create_project` may seed unticked text. These writes deliberately do NOT bump `updated_ts` (a tick must not 409 someone's open modal). Type templates carry `types[i].checklist` (strings, or `{text, optional}` - see below), authored in Admin > Types under the description template. Client: one renderer `checklistMount` ('page' = item-page card under Description; 'compact' = collapsed tick-only line in the edit modal + List panel), `checklistDraftMount` for New Item + Admin, chips via `checklistChipHtml` (List rows, Kanban cards). A PERSON closing an item with open steps gets one non-blocking confirm (`checklistCloseOk`: modal save, item page/panel status, List bulk, Flow Kanban drop); a Jira-driven close never prompts and leaves the steps as they were.
- **Optional checklist steps (CHECKLIST-OPTIONAL-1):** a template step is a plain string (required) or `{text, optional:true}`; Admin > Types gives each step an Optional switch (`checklistDraftMount(..., {optionToggle:true})`). Optional steps are copied into new items like any other (included by default; the creator removes what does not apply) and carry `optional:true` on the item step (kept by ticks, recurrence, and `PUT .../checklist` unless the client sends `optional`). They show an "optional" tag, are left out of `checklistCounts` (chip + "x of y done"; when EVERY step is optional the counts use them all) and out of `checklistOpenSteps`, so they never trigger the close prompt. The server only stores the flag.
- **Set / change the reporter (REPORTER-EDIT-1):** for an item staff create by hand for someone who emailed the team. A reporter is a Flow user (`reporter` = username, no `reporterEmail`) or someone outside Flow (`reporter` = name, `reporterEmail`). An outside reporter makes the item a TICKET with `source: "email"` (a portal item keeps `"portal"`); every reporter-facing gate goes through **`_is_reporter_ticket`** (`source in ("portal","email")`): `/api/ticket-reply`, `/my-tickets` (still only Orgs with `intakeEnabled`), `_reporter_email` (complete / deferred / @reporter emails), `_notify_reporter_status`, and the client `@reporter` typeahead. New Item has a Reporter picker in Ownership (create only; `reporterPick: {reporter, email, notify}`, validated by `_resolve_reporter`: known username, or valid email on an allowed `intakeDomains` domain); `notify` (default ON) sends the "We've received your ticket" confirmation to the reporter only. Existing items: `PUT /api/items/{pid}/reporter` (admin/editor) from a "Change" button on the item page Reporter field and modal Item Info -> `openReporterDialog`; audits `reporter:change`, emails only when the email changes, points the primary linked Jira issue's reporter at the same person (best-effort, `jiraWarning` on failure), blob-only write (no `updated_ts` bump). The fields stay `SERVER_OWNED_FIELDS`. The `/ticket` token is per item, so a replaced reporter's old link still works. Create still accepts raw `reporter`/`reporterEmail`/`source` (tests + legacy) unvalidated.
- **Portal Types by department + Type questions (PORTAL-DEPT-TYPES-1 / PORTAL-QUESTIONS-1):** config `intakeTypeDepartments` {type: [department]} (Admin > Ticket portal, a "for: All departments / Only ..." picker per Type) keeps a ticked portal Type off the list until the reporter picks one of those Departments (IT: Onboarding/Offboarding for Human Resources). The Department is self-chosen, so it sorts request types and verifies nobody. `_intake_types(team, dept)` is the one rule; a limited Type whose department names all went stale is offered to nobody (fail closed), and `intake_submit` refuses a limited Type without its Department even when nothing else is offered. `/api/intake/config` adds `deptTypes` {dept: [extra types]} + `questions`; the form shows Department above Type. A Type's `portalQuestions` [{id, label, kind: text|long|date|pick|yesno, required, help, options}] (Admin > Types > Template) are asked between Summary and Details; `_intake_answers_html` checks them (422 before anything is stored) and puts escaped `<p><strong>Label:</strong> value</p>` lines at the top of the description, Details below in a `<p>`. Answers are description text, not fields.
- **Images in the New Item description (PRECREATE-ATTACH-1 Stage C):** the create editor's toolbar is `_FRZ_TB_CREATE_IMG` (`_FRZ_TB_CREATE` + image; the Admin type-template editor keeps `_FRZ_TB_CREATE`). An image from the button, a paste or a drop goes up through the Stage A draft upload (`_frzUploadDraftAtt(file, true)`, so it also lists under Attachments) and is inserted after the selection, or at the drop point, as `<img data-att-key="intake/{team}/...">` with a local blob preview (`ed._frzDraftImg`; `_frzInsertImage` routes there when the editor has it). A paste the editor took sets `e._frzInline` so the document paste listener doesn't attach it twice. Removing the file from the create Attachments list removes the image (`window._frzCreateDropImg`). On create, `create_project` repoints each image to its promoted `items/{pid}/` key (`_repoint_draft_images`); an image whose file was not promoted (removed, bad token, failed copy, someone else's intake key) is taken out of the description.
- **Pulled items take the Jira reporter (JIRA-REPORTER-PULL-1):** `_construct_pull_item` sets `reporter` from the issue's Jira reporter (`reporter` is in `_PULL_FETCH_FIELDS`) via `_jira_reporter_to_flow`: `jiraAssigneeMap` accountId -> username, then Flow user by email, then an UNAMBIGUOUS display-name match (`_resolve_assignee`'s rule), else the Jira display name as plain text (no email, so never a reporter ticket). No Jira reporter -> the pull actor, as before. Set at create only (not in `_PULL_REFRESH_FIELDS`). Existing pulled items were backfilled once (191 on development, 2026-11-16); that one-time backfill was removed in Stage 3 of the 2026-12 review. syncChildren copies are not touched.
- **Children become Jira Sub-tasks (JIRA-CHILD-SUBTASK-1):** "Create Jira issue" on an item with a Parent Item reads the parent's Jira issue in the same Jira project (`_jira_parent_ticket`, then `_jira_child_plan`, which GETs its issuetype + parent). Under a Story/Task/Bug (hierarchy 0) the child is created as the project's sub-task type (`_subtask_issuetype`: the one named Sub-task/Subtask, else the first; a mapping that already names a sub-task type is kept) under it. Under a sub-task (a Flow grandchild) it becomes a Sub-task of THAT issue's parent, because Jira can't nest sub-tasks. Under an Epic or Roadmap Item it keeps its mapped type and is placed inside, and if Jira refuses that parent (400) it is created loose. A parent with no issue in the project, or a failed lookup, creates it as before. The Flow Type never changes; existing issues are not moved, and re-parenting later does not move the Jira issue. The response adds `issueType`, `jiraParent`, `placed`, `loose` for the toast; the `jira:create` audit row records `jiraParent`; the Create buttons' tooltip comes from `_jiraCreateHint(p)`. Builds on JIRA-SUBTASK-1 (a mapped sub-task type needs a Jira parent: plain 422 without one).
- **Ticked checklist steps can't be renamed (CHECKLIST-LOCK-TICKED-1):** a ticked step keeps its who/when, so `put_checklist` refuses a text change on it (422, "Untick it before renaming it") and the item page doesn't open the rename box on it. Unticked steps rename as before (admin/editor, audited).
- **Planning > Releases follows the filter bar (RELEASES-FILTER-1):** one check, `_planFilterPass(p, f, team?)` with `_planFilters()` / `_planFiltersOn()`, covers the Planning chips (Team, Status, Type, Assignee, Priority, Department) + the rail Space, and is shared by the Plan backlog (`backlogItems`, which now also honours Assignee), Shipped (`_shipPool`; Team tests the server's effective team) and the release list (counts + expanded list; a release with no matching items is hidden, with a "hidden by the filters" note). Display only: release notes and feature flags still use every item in the release. Shipped has no Team picker of its own (SHIP-TEAM-OFF-1): the filter bar's Team chip narrows it, and a single picked Team names the Copy text and the Resolved by "also fixed" group. **SPRINTS-FILTER-1** does the same for the Sprints tab: `sprintStats(sp, f)` narrows live items and snapshot rows (tested against the item as it is now; a deleted item never matches), carry-over counts only matching not-completed rows, sprints with no matching items are hidden with a note, an opened sprint says "Showing N of M". Completing a sprint still uses every item (`sprintItems`). **SPRINT-PANE-FILTER-1**: the Plan tab's sprint pane filters its cards + counts the same way ("Showing N of M", "No items in this sprint match the filters"); capacity, maintenance duty and Start/Complete still use every item.
- **Resolved by (RESOLVED-BY-1):** finished items on the Teams in config `resolvedByTeams` (Admin > Teams "Resolved by" checkbox; development = Support) carry server-owned `resolvedBy` = `{by: "dev"|"support", team, who, sure, src: "jira"|"person", why, at, setBy?}`. `_rb_classify` reads the primary Jira ticket (changelog + comments + the dev-status summary): linked commit/branch/PR or a "Code Review" status = dev, sure; no developer and never In Dev/In QA/Code Review = support, sure; else lean, not sure; no Jira ticket = support. A developer = a Flow user whose Team is NOT tracked, or a non-Flow Jira assignee; their Team = Flow Team, else the Team most of their Jira tickets sit on (`_rb_context`). The server sync tags items finished in the last 30 days (40 Jira-checked items per run, re-checked about daily for 14 days); history = `tools/backfill_resolved_by.py` (dry run by default, `--commit` backs up the DB first). `PUT /api/items/{pid}/resolved-by {by}` (admin/editor) = a person's pick, which the sync never touches. Blob-only json_set writes (no `updated_ts` bump), audited, never synced to Jira, dropped on recurrence. Dev Teams also get Gantt credit (GANTT-OW-CREDIT-1): in per-Team rows, a finished Support item Resolved by a dev Team adds a hatched part to that Team's Other work column (it stays in Support's row too). Shown on Planning > Releases > Shipped (tag per row that flips on click, a Resolved by filter, a split line with "N to check", and "Also fixed for Support" when one dev Team is picked; the items stay counted under Support) and as the first row of the item page's Notes & Resolution. Separate from the FIELDS-1 Resolution Type.
- **Dev Teams see the Support items they fixed (RB-FILTER-1):** on Planning > Releases only, a finished Support item Resolved by a dev Team (`resolvedBy.by==='dev'`) matches that dev Team in the Team chip as well as Support (`_rbCredits` / `_planFilterPassRb`; every other chip still applies). The release list + an opened release include it; Shipped lists it in the "Also fixed for Support" group, now for any picked dev Teams (picking Support keeps it in the main list, never shown twice). Plan backlog and Sprints are unchanged.
- **Releases are made from Shipped (RELEASE-FROM-SHIPPED-1):** "Create release" on Planning > Releases > Shipped ticks every shown item not already in a release (untick what should not go), names it for the month's last day (`26.11.30`), creates it Released (dated that day) and links the items in ONE `POST /api/items/bulk` (`release` is a bulk field, checked against existing release ids; the response's `updatedTs` refreshes the client's copies so the next edit doesn't false-409), then generates its release notes. A release that already has the name gets the items added. Shipped folds to one line with its caret (SHIP-COLLAPSE-1; expanded by default, remembered per browser in localStorage `frazil_ship_collapsed`) so the list is in reach. The Releases list below is the history (newest first, Edit/Delete, notes, flags); the plan-ahead parts (+ New release, Mark released, Reopen, + Add items, remove) are gone - an item's own Release field can still move it.
- **Gantt sprint backstop (GANTT-SPRINT-DATES-1):** in a parent's derived roll-up bar, a descendant with no start/due/revised of its own uses its sprint's dates (`sprintId`, else the last sprint in `sprintHistory`; `_sprintSpanOf`). Display only, never written or counted in capacity; the bar's tooltip says how many items' dates came from a sprint.
- **Unfinished work runs on past its dates (GANTT-LATE-1):** `_lateEndOf(item, endIso)` - an unfinished item whose end (revised, else due, else its sprint backstop) has passed carries its bar on as the hatched `.bar.overrun`: to the Active sprint's end when it sits in that sprint (Jira carry-over keeps the old sprint's dates), else to today when it has STARTED (active, not parked/deferred). Unstarted work that missed its dates is left alone. Roll-ups keep their planned span and add `lateEnd` (+ `carried`/`lateN` for the tooltip; the Schedule date turns red); own-dated items and parents draw it after any release / PARENT-OVERRUN-1 segment; such rows stay in the Now window. Display only, never written, never counted in capacity.
- **Roll-up bars show work in progress (GANTT-WIP-FILL-1):** a parent's derived bar fills solid green for the finished share of its leaf work (ROLLUP-PROGRESS-1) and then a lighter green (`.derived-wip`) for the share in an active, unfinished status (`_computeRollup`'s `active`). Only a parent with nothing finished or started keeps the faded dashed outline. Tooltip: "N of M finished, K in progress". Display only.
- **Gantt View menu + chip fold (GANTT-VIEW-MENU-1):** the Gantt toolbar's own settings are ONE `view` opt (`CFG.gantt.opts = ['view']`) on the right of the filter row: Time (Now/All) + Items (Projects only/Everything) as segmented buttons (URL state, GANTT-FOCUS-1), Group by (`#groupBy`), and per-person chart switches - Sprints band (only when the Org has dated sprints), Capacity (only when grouped by Team), Projected finish - plus Reset to default. `_frzBuildViewMenu` redraws the open menu in place after each change. The button reads "View: Now · Projects" with a "+N" badge for settings changed from the default (`_frzGanttViewState`). A new Gantt option goes INTO this menu, never onto the toolbar. On every view, `_frzFoldChips` (after each `renderBar`; a resize redraws the bar) folds the right-most filter chips into a "+N more" chip when the row overflows (the first chip always stays; Space/board/saved chips never fold); it lists them and opens the chosen chip's menu.
- **Projected finish (GANTT-PROJ-FINISH-1):** `_computeRollup` adds `projEnd` = today + leaf work left x 42 / leaf items finished in the last 6 weeks (`itemFinishDate`); none with fewer than 3 recent finishes. `_projMark` draws a tick + date on derived roll-up bars and own-dated parents (via `_kidsSpanOf`): blue when on or before the due date, red with a dotted line from the bar's end when after; the bar tooltip says the pace. Per-person switch `frazil_gantt_proj` (default on). Display only.
- **Baselines (GANTT-BASELINE-1):** a frozen copy of each open project's start + due (projects = `projectTypes`; own dates with revised winning, else rolled up from its work like the derived bar, sprint backstop included - `_baseline_items`), in the per-Org `baselines` table. The quarter's automatic one (`quarter` = '2026-Q4', unique) is taken the first time `GET /api/baselines` is read in a new quarter; admins take one any time (`POST /api/baselines {name}`) and delete their own (`DELETE`, never the automatic one). `GET /api/baselines/{id}` returns `items` {pid: {s, d, n, t}}. Gantt: the View menu's "Compare to baseline" switch (per person, default off) + picker; each row gets a badge by its name (+Nw at 4+ days later, Nw early, On plan, New = a project created after the baseline) and a grey planned bar under its bar (`_baseCmp`; team-split rows compare the whole project via `_rollupAll`), and a summary card at the chart's bottom-left (`#ganttBaseSum`, a child of `.gantt-outer` so it hides with the Gantt) counts on plan / slipped / early / new / no longer in the plan. Display only. `tools/backfill_baseline.py --team X --as-of YYYY-MM-DD [--commit]` rebuilds a past quarter's automatic baseline by undoing audited start/due/revised/status/type/parent changes since that day (dry run by default; --commit backs up the DB first).
- **Gantt tooltips wait (GANTT-TIP-DELAY-1):** bar, expected-diamond and release-marker tooltips go through `_gtipDefer(el, show)` / `_gtipHide`: they open once the pointer has rested `_GTIP_MS` (550ms) and then stay where they opened until it leaves (no following the pointer); the item-name description tooltip waits the same. A new Gantt hover tooltip should use the same pair.
- **Gantt hides untouched New requests (GANTT-NEW-HIDE-1):** an item in the default status (`statusIsDefault`) with no dates, no assignee and nothing under it assigned, started or dated is left off the Gantt (List + Plan backlog still have it); a footer row counts them with a Show button (this session only). Flow shell only.
- **Sprint over Flow's guessed start (GANTT-SPRINT-GUESS-1):** `startAuto` (server-set, never client-settable, cleared when the start changes or Jira supplies its Start date, dropped on recurrence) marks a start Flow chose when an item went active with no start (`_stamp_start_on_activate`). In a parent's roll-up such an item uses its sprint's dates, like an undated one. Existing items: `tools/backfill_start_auto.py` (dry run default; `--commit` backs up, marks starts that still equal the audit's "Start date set to X (moved to an active status)").
- **"+ Add a checklist" only on templated Types (CHECKLIST-TMPL-ONLY-1):** the item page offers it only when the item's Type has a checklist template; items that already have steps always show them. Ad-hoc to-dos go in the description's checkbox list. **CHECKLIST-STAGE2-1:** the button reads "+ Add the <Type> checklist (N steps)" and fills in that template's steps (unticked, optional flags kept) via `PUT .../checklist`; a public portal ticket gets its Type's steps at submit (`_intake_type_checklist` -> `_checklist_fresh`, best-effort). Several named templates per Type: not built (deliberately). **CHECKLIST-RETYPE-1:** `update_project` adds a Type's template steps when an item's Type CHANGES to one with a template and the item has no steps yet (IT's portal only offers Task, so staff re-type tickets to Onboarding/Offboarding afterwards); existing steps are never replaced, and the portal never shows steps.
- **Admin page (ADMIN-PAGE-1, client-only):** while in Admin the left rail is replaced by a grouped admin menu (`#frzAdmNav`, root class `frz-admin-active` toggled in `renderRail`): Back to Flow, then People (Users, Teams, Departments & Locations, Availability) / Work setup (Spaces, Types, Statuses, Reasons, Terminology) / Integrations (Jira, AssetHub, Slack) / Organization (Views & Access, Ticket portal, Audit log -> `/audit`, Data, System [operator-only]). `_ADM_MENU` is the single definition (slug, pane, label, description, "+ Add" label). Every section is one `.admin-pane` inside the re-parented classic admin box; `_frzAdmBuildPanes` (build time) adds the new panes by MOVING existing sections (portal/terminology out of Organization Settings, Project types onto Types - whatever is left in `#teamSettingsTab` is the Jira page), and `_frzAdmDistribute` (end of `renderTeamSettings`) moves the Slack card to Slack and SLA + digest to Ticket portal, and hides the duplicate Jira on/off card. `/admin` = Users; old ADMIN-URL-1 slugs are aliases (`_ADM_ALIAS`). Each page has a header (crumb, title, one line, "+ Add" that opens the pane's `.frz-adm-addform`, closed by default). Phone / hidden rail: a pill row in the header. A new admin section = an `_ADM_MENU` entry (+ an `_ADM_INIT` entry if it needs a render on show). On Admin the top-bar box searches items (`_searchGlobal`); an item opened from Admin keeps `state.view==='admin'` underneath (Back returns there) but `renderRail` shows the main rail while `state.onItem` (ADMIN-ITEM-RAIL-1).
- **Top-bar view tabs fill the room (TAB-FIT-1):** `_frzTabLayout`'s window-width bands (3/5/7 tabs) are a MINIMUM; `_frzFitTabs` (scheduled after every `_frzTabStrip` draw and on resize, which a rail collapse fires) measures each tab once (`_frzTabW`) and the width `#frzLeft` really has, and raises `_frzTabFitN` to every tab that fits (More only for the rest; the active view always shows). It never shows fewer than the band.
- **Natural `item_key` List sort:** `list_items` (`GET /api/items`) sorts the `item_key` column **numerically** — text prefix (case-insensitive) then the trailing integer as a number, computed before `LIMIT/OFFSET` so it's correct across pagination (FRAZ-1, FRAZ-2, … FRAZ-10, not FRAZ-1, FRAZ-10, FRAZ-2). Blanks last in both directions. Only the `item_key` sort branch; literal SQL, whitelisted column + sanitized direction. Shared endpoint → also fixes the classic `/` List.
- **Security rules from the 2026-12 review (SEC-STAGE1, `design/code-review-2026-12.md`):** `require_auth` reads the user record on every request - the STORED role wins over the token's, a deleted user is signed out (so a test token needs a real user: `conftest` wraps `server.create_token` to add a missing user with the minted role; a test that hand-crafts a token must add its user itself), and renewals carry the current role; `/audit` goes through `require_auth` too. Every password write calls `_bump_token_gen` (other sessions end; a caller changing their own password gets `X-Renew-Token`). Every write of the whole `users` array (config PUT AND `/api/import`) goes through `_guard_users_write`: a non-primary admin cannot change the primary admin's email or another admin's password/email/role. Only the primary admin's `/api/export` carries password hashes. Jira proxy routes take keys through `_jira_key` / `_jira_scoped_key`: real keys only, and only issues in the Org's mapped Jira projects or linked to its items. Because linking is what puts an issue in scope, a NEW link (link-issue, create-issue, an item save that adds to `jiraTickets`) must be in a mapped project (`_jira_mapped_key` / `_jira_check_added_links`; older links stay). A non-primary admin cannot remove or rename another admin. A rename in the Users form sends a transient `_renamedFrom` (USER-RENAME-1), so the person keeps their password, Microsoft link and session generation (audited `user:rename`); a self-rename gets `X-Renew-Token` for the new name. Parse stored/remote HTML with `_inertDiv(html)` (or a `<template>`), never `document.createElement('div').innerHTML` - a detached div still loads `<img>` and fires `onerror`. CDN scripts carry `integrity` (bump the hash with the version).
- **Portal and token rules from the 2026-12-22 review (Release A, `CODE_REVIEW_2026-12-22.md` H-1/H-2):** one `_sign()` signs sign-in tokens AND the portal's links (ticket, my-tickets, password, opt-outs), so other signed text can be shaped to parse as a session. Therefore: `decode_token` takes only the 5-field form and only for an Org that exists (`_org_exists`: valid, unreserved name + its `roadmap.db` on disk); `_RESERVED_ORG_NAMES` (the first word of every other token) can never be Orgs (`valid_team`, `--new-team`); `db()` never creates an Org folder (only `--new-team` and boot's development Org do; tests make the folder first, as the `team` fixture does); a missing `config` table reads as signed out, not fail-open. Emails are checked with `_EMAIL_RE` (ordinary addresses only, no colons). There is no default password: an Org made without `--new-team`'s `.init_password` gets a random one (`reset_password.py` sets it), made only when the Org has no users yet. `/ticket`'s "All your tickets" opens the `/my-tickets?email=` landing, which emails the private link, instead of printing it; `/api/intake-track` needs Turnstile when the keys are set, and the report page's "Email my tickets" box hands off to that landing. Tests cannot send mail: conftest blanks `MAIL_FROM`, removes AWS credentials and replaces `send_email` / `send_email_attachment` with a stub that raises (a test that wants mail stubs them itself), and keeps `admin` / `frazil123` for test Orgs by wrapping `_get_init_password`.
- **Data-safety rules from the 2026-12-22 review (Release B, `CODE_REVIEW_2026-12-22.md` H-3/H-4/H-5, M-2/M-3/M-8):** Flow numbers new items: `create_project` drops a client `itemKey`, and `_next_key_seq` skips any key an item already has (one key held ahead of the counter used to fail every later create). Import refuses a Full Backup file (`_meta`, or `{id, data}` items) before anything is deleted, in the page and on the server; a Full Backup is restored on the server by the operator, and Admin > Data says so. Jira's own 401/403 reach the browser as 502 via `_jira_upstream_error` (a Jira 401 used to sign people out of Flow). A resumed transfer re-checks the Org recorded on the item (valid, portal open, Space offered) and drops a marker that fails; Import drops pending transfer markers. `SYS_STATUS_USERS` entries are `org:username` (`_is_operator`; a bare name matches nobody), and `/api/sys/companies` needs the admin role too. `_auto_release_recurring` also creates the missing next cycle of a recurring item finished in the last 14 days (`_recur_next_cycle_missing`; older ones stay ended), counted as `respawned`. The editor overdue-recurring exception in `_enforce_editor_status` is gone: editors cannot set Released on any item.
- **What the server accepts, from the 2026-12-22 review (Release C, `CODE_REVIEW_2026-12-22.md` H-6, M-4, M-5, M-1, M-14):** every item create and update runs `_check_item_fields`: `status` must be one of the Org's statuses for every role (an unchanged one passes; blank on create takes the default; bulk edit too), `storyPoints` a number (numeric text becomes one), `deferRevisit` a YYYY-MM-DD date, name 500 characters, description / notes / resolution / releaseNotes 4 MB, any other field 1 MB. `_ITEM_CLIENT_FIELDS` lists the fields the page writes; a name not on it or `SERVER_OWNED_FIELDS` is LOGGED once (`[ItemFields]`) and kept - step 1 of two (J.R. 2026-12-23: log a week, then a later release drops unknown names; add a new item field to the list). Create drops the server-set fields (reporter = the creator unless `reporterPick`; reporterEmail, source, createdAt, completedAt, firstResponseAt, resolvedBy, sprintHistory, recurrence_parent...), so tests that need a portal ticket write those fields to the DB. Tests that use a status outside the default list (New, Done, Blocked...) list it with the `allow_statuses` conftest fixture. Activity `item_id` is an int. Comments 4 MB, to-do titles 1,000 characters. A viewer's `@reporter` comment emails nobody and stays off the `/ticket` page. The "Ticket received" subject is `[KEY] Ticket received`. Jira: the operator lists each Org's Jira projects in .env `JIRA_ORG_PROJECTS="org:PROJ,..."` (`_jira_project_allowed`; unset = none, `*:*` = all, for local work and tests - conftest sets it); `_jira_mapped_projects`, the linked-key scope, the pull JQL, the assignee list and `/api/jira/projects` only see allowed projects, `jiraProjectMapping` saves only allowed ones, Import drops links to others (`jiraLinksDropped`), and `_jira_req` / `_jira_req_multipart` refuse a path whose `/issue/` segment is not a key, a number or createmeta. The app page sends a REPORT-ONLY `Content-Security-Policy` (`_CSP_POLICY`); browsers post what it would block to `/api/csp-report`, logged once per (directive, source) as `[CSP]` - enforce the parts that hold after a week of reports. In the page, a value inside a quoted JS string in an inline handler goes through `jsA()`, not `esc`/`escA`.
- **Saves, from the 2026-12-22 review (Release D, `CODE_REVIEW_2026-12-22.md` H-7, M-6):** item saves send only what changed. `API.put` to `/api/projects/{id}` compares the body with `API._itemBase` (each item as the server last returned it: `/api/all`, `GET /api/projects|items/{id}`, a create, a save) and sends only the fields that differ plus the `_` control keys; with no copy yet it sends the whole body. Callers keep sending `{...p}` - the trimming is in one place. So `update_project` must treat a missing field as unchanged: the Parallel Resources lock only checks a body that carries it, the weeks rule also checks the pair as stored, and a Team pick counts only when the save CHANGES `dev`. The Team follows a new assignee only when it was blank or still the OLD assignee's Team (RELEASE-E N-9, J.R.: a Support ticket handed to a developer stays Support). Opening an item no longer writes it (the sprint-history backfill is display only). A description save changes the local copy only after the server took it; a failed one keeps the editor and the draft. A same-item redraw (an inline field save) leaves an open description editor alone (`_ipDescEditFor`). Whole-list config saves carry a version: `/api/all` `configVersions` + the `X-Config-Version` header on the boards/sprints/releases/assignment-types GETs and every list save; the page sends it back as `X-Config-Base`, and `_cfg_base_check` (inside the write's locked block) answers 409 "Someone else changed this list..." when the stored list moved on. No header = accepted (older tabs). `users` is not versioned. Saves of one key from one tab run one at a time (`API._cfgQueue`).
- **Second-pass review fixes (Release E, `CODE_REVIEW_PASS2_2026-12-22.md`):** a comment's `item_id` must be a whole number naming an item that exists (`_item_id_param`; text used to reach `/audit` raw, which now escapes the id too). `API.put` folds a successful item save's reply into the `projects` entry (`API._adopt`) so the page copy and the save base move together, and a List bulk edit moves the base for the fields it set (`API._afterBulk`). Only `boot()` takes list versions from `/api/all`; other loads only fill unknown keys. Routes that write a list themselves return `configVersions` (seed-reasons, seed-assignee-map, pull-floor, mirror-sprints), which `API.post` takes. A recurring item records the next cycle it spawned (`recurNext`, server-owned, never inherited): a deleted next cycle stays deleted; the timer pass decides without the lock and locks only what may change (`_recur_needs_look`). Import runs each item through `_import_item_check` before deleting anything: it keeps the server-owned fields (a restore) but refuses wrong types / markup in a status / a bad reporter address, and drops attachments not under `items/{id}/{attId}/`, non-http(s) `extLinks` (`links` are item-to-item links, not URLs) and CC addresses off the Org's intake domains. Transfer applies the RECEIVING portal's rules (reporter address on its domains or 422, CC filtered to them, text fields checked) and writes the history row with the copy. The Jira sync reads its config once per item and skips the write when nothing but the "last synced" stamp changed (refreshed after 6 hours). Smaller: `/beta//x` redirects to `/x`; editors cannot CREATE a Released item; non-numeric weeks on update is 422; a stored role outside the four signs the person out, and a users write refuses unknown roles and odd usernames; `/api/csp-report` is rate-limited, takes known directives only and strips line breaks; an unchanged `jiraProjectMapping` entry is never refused; a 403 that is not the role gate shows its own reason in the page. Caddy compresses Flow (`encode zstd gzip`).
- **Review leftovers (Release F, `CODE_REVIEW_2026-12-22.md` + pass 2):** renaming a status or Space in Admin runs on the server (`POST /api/admin/rename {kind: status|space, from, to}`, admin, `X-Config-Base` on the list): the list, every config key that stores the name (`statusIs*`, `statusIgnoreConflicts`, `jiraStatusMapping` keys, `jiraPullStatusMap` / `intakeProjectStatus` values, Space `statuses`, board columns + drop status; for a Space `productIgnoreConflicts`, `jiraProjectMapping`, `intakeProjects`, `intakeProjectEmails`, `intakeProjectStatus`) and the items, in one transaction; items keep `updated_ts` and their time in status (`status_since` is renamed first); the page reloads after. A NEW config key that stores a status or Space name must be added to `_rename_in_config`. Linking an asset to an already-finished item sends its AssetHub service event for that asset only (`_dispatch_service_events(..., only={publicId})`, J.R.). The Jira description replace reads Jira first and answers 409 when the words changed since Flow last replaced them (table `jira_desc_state`, a fingerprint of the words, read back after each push); the page asks and resends with `force` (audited `jira:desc-force`). A new user record gets server-owned `tokenSince`; a token issued before it is refused (a deleted name added back no longer revives old tokens). Only the primary admin can revoke/restore another admin or switch them off Microsoft. `/ticket` opens only reporter tickets and leaves out attachments uploaded by Flow users. Every response carries nosniff, `X-Frame-Options: SAMEORIGIN`, a Referrer-Policy and HSTS (`_SecurityHeaders`); token pages (`/ticket`, `/my-tickets`, `?t=`/`pwtoken=`/`token=`) are `no-store` + `no-referrer`. A lock timeout answers 503 + `Retry-After` and the page retries once (`API._withRenew`). The timer commands exit 1 when a step failed (`_run_failed`). The notification poll skips hidden tabs. Indexes: `audit_log(project_id, ts)`, `activities(activity_type, status)`, `projects(archived, updated_ts)`. The classic top bar shows the Flow mark (`img[data-flow-mark]`), not the old frazil.com logo.
- **Lost-edit rules from the 2026-12 review (Stage 2, `design/code-review-2026-12.md`):** a block that READS a row, the users array or a config array and writes it back opens `db(team, immediate=True)` (BEGIN IMMEDIATE: the write lock is taken before the first read, so a second writer waits and then reads the first one's result). Keep network calls and bcrypt OUT of such a block, and never WRITE through a second `db()` connection inside one (it waits on the lock and times out after 5s; reads are fine). A write that follows a slow Jira call re-reads the row inside its own locked block and merges only its fields. `boot()` starts each Org on its own (a broken DB lands in `BOOT_FAILED` and the log, the rest start). Every person's item save runs `_item_save_rules` (Blocked binding, assignee by username, Team follows assignee, completedAt / firstResponseAt, SLA clock) - `update_project` AND the List bulk edit, which also applies the editor status rules (refused items come back in `skippedWhy`) and the post-save hooks. Recurring items past their due date are released by the server (`run_recurring_release`, from the `--sync-jira` timer), not the browser. JSON import keeps item ids and commits in one transaction. "Create Jira issue" tags the issue with the `flow.item` property and a retry within 30 minutes links that issue instead of making a second. Outside-review fixes (2026-12-15): bcrypt runs BEFORE the lock (`_prehash_users` for users saves and imports); a check that usually finds nothing to write (reminders, the quarter baseline, the boot key/department backfills) looks without the lock first; AssetHub calls never run while holding an item (Refresh merges only `assetCache` into a fresh read). The recurring release skips the reserved Transferred / Duplicate statuses. A bulk edit closes stray Blocked flags like a single save (`_clear_blocked_flags`) but emails NO reporter (J.R.: a bulk close must not send one email per ticket; a single close still does). The import clears per-item rows (`_IMPORT_ITEM_TABLES`) of items not in the file, all of them when the file names another Org (the client export carries `_team`, the import sends `sourceTeam`), and the access grants when it names none (to-dos are never deleted, they only lose the link to an item that is not kept); key counters move past the imported keys. The Jira create retry matches the requested type (recorded in the property), skips keys the page already shows (`known_keys`), answers 409 while an earlier attempt is still running (`jira:create-start` / `-failed` audit rows) and adds the missing remote link on reuse.

**Logo assets (BRAND-ICONS-1)** are base64-embedded data URIs, consistent with the two-file deploy: one mark, the Frazil-blue tile with the white "f" (`FLOW_LOGO_MARK`, 128px). The expanded masthead and the User Manual pair it with "Flow" as live text (`.frz-lockup` / `.frz-man-lock`, Lato 900 in the theme text colour, so it reads in dark mode); there is no wordmark image. Collapsed rail / hidden-rail top bar = the tile alone at 34px; sign-in + set-password walls = `img.flow-wall-mark` at 52px. `server.py` carries the same mark as `_FLOW_MARK_PNG` (portal pages via `_flow_mark`, emails via `/brand-mark.png`; on a blue bar it sits in a white box).

---

## Rich-text editor (Tiptap) — read before editing Description/Comments in the Flow shell

The item-page **Description** and **comment composer** (incl. reply threads) use a **Tiptap/ProseMirror** editor, beta-only, behind the **`richTextEditor`** config flag (default ON). It lives entirely in the beta module of `roadmap.html`. Flag OFF / viewer / CDN-load failure → the classic lightweight `.rte-box` editor + `#ipCommentText` input, unchanged.

**Loading (no build step):** Tiptap is loaded as **ESM from CDN**, pinned — `@tiptap/*@2.27.2` via `esm.sh`, `dompurify@3.1.6` UMD via jsDelivr — by `_frzLoadTiptap()` / `_frzLoadDOMPurify()` (lazy, cached). There is **no UMD build of a full Tiptap editor**; ESM-from-CDN is the only no-build path. `esm.sh` is therefore a **prod runtime dependency for editing** (acceptable for beta; "self-host the editor bundles before real rollout" is on the record). A CDN/import failure degrades gracefully to the classic editor (never a blank box).

**Shared factory:** `_frzMakeExtensions(T)` builds the extension set + custom nodes used by BOTH the description and comment editors (one definition, no fork). Custom nodes: **Mention** (`span.frz-mention[data-u]`), **Image** (extended with a durable `data-att-key`), **Highlight** (`mark.frz-hl`), **InfoPanel** (`div.frz-panel[data-variant]`), **Expand** (`details.frz-expand[data-title]` + `summary` + `div.frz-expand-body`). `_frzBuildToolbar(ed, opts)` is config-driven (`opts.buttons` set + `opts.place` callback): the description uses the full set in the card header; comments use a **trimmed** set (`_FRZ_TB_COMMENT`: bold/italic/strike, lists, link, image — no blocks).

**Storage = sanitized HTML** through a strict **DOMPurify allowlist** (`frzSanitize` / `_FRZ_SANI_CFG`), applied on save. Explicit tag/attr allowlist; **no inline `style`** (so pasted colors/fonts/table-widths are dropped — intentional; tables are structure-only), no scripts/handlers, `data:`/`blob:` blocked, `class` filtered to a set (`frz-panel/frz-expand/frz-expand-body/frz-mention/frz-hl`), `iframe` **host-gated** to a video allowlist (YouTube/Vimeo/Loom). Old plain/HTML descriptions + comments render unchanged.

**THE round-trip rule (hard-won — the "vanish on refresh" bug):** every custom node's **`parseHTML` must match the exact stored/sanitized form** and its **`renderHTML` must re-emit it**. A parse/render mismatch silently drops the node on reload, and the next save persists the loss. Examples already burned in: the Image node matches `img[data-att-key]` (not just `img[src]`) because stored images are **src-less** (the presigned `src` is disposable, resolved at render); panels/expand carry `data-variant`/`data-title`. Verify any node change with a **two-cycle** round-trip (insert → getHTML → sanitize → setContent → ×2 → identical).

**Inline images** reuse the existing S3 attachment pipeline (`uploadAttachment`) — no second path. Stored as `<img data-att-key>` (no `src`); `_frzRehydrateEditorImages` (editor) / `rehydrateInlineImages` / `_frzRehydrateCommentImages` (rendered) resolve the key → a fresh presigned `src` at display; `src` is stripped again on save. **@mentions** reuse the existing menu (`_openMentionMenu`/`_mentionUsers`) + the document-capture keydown (`_wireMentionKeys`, installed by `_frzWireMentions`).

**Jira description sync:** push a **basic subset only** (bold/italic/lists/links/code/quote/headings); rich blocks (tables/panels/expand/images) are **local-only** — `_frzStripLocalOnly` removes them and change-detection runs on a **normalized basic-subset string** (`_frzBasicSubsetText`), so editing only a local-only block produces **no phantom Jira diff**.

**Checkbox lists in descriptions (DESC-CHECKBOX-1):** Tiptap `TaskList`/`TaskItem` (`nested:false`), offered by the "☑ List" button in the description, edit-modal (`_FRZ_TB_MODAL`), create and Admin type-template toolbars - NOT comments. Stored as `ul[data-type=taskList] > li[data-type=taskItem][data-checked]`; the `<label><input>` the node renders is stripped by both client sanitizers (no form controls stored), so `data-checked` must stay on BOTH allow-lists (`_FRZ_SANI_CFG` and `_SRH_SAFE_ATTRS` - the modal loads `#fDesc` through the latter, so dropping it unticks every box on a modal save). Read views draw the box in CSS from `data-checked`; anyone who can edit the item can tick a box straight from the item page read view (capture click on the box gutter -> `_frzPersistDescription`). These are answers in the description, not the checklist: no who/when, no audit row, no close prompt. Jira gets bullet lines prefixed "☑ " / "☐ " (`htmlToADF`); the server's public render (`_sanitize_html`, portal + emails) prints the same glyphs.

**Comment threads (single-level):** `renderItemPageComments` delegates to **`_frzRenderThreads`** on `frz-beta-active` (classic stays flat) — top-level **newest-first**, replies nested + **chronological**, expanded by default with a collapse toggle. The reply composer reuses the shared editor (one open at a time) and posts with `parent_id`. The composer sits at the **top** of the thread (`_frzPlaceComposerTop`, re-applied on every render). `_renderCommentBody` renders a rich body (one that starts with a known block tag) sanitized inside `.frz-rte`; plain bodies keep the classic escape + `@mention` path. See the server side under "New `server.py` surface".

**Throwaway spikes** `spike.html` (editor + tables torture test) and `spike-sanitize.html` (allowlist auto-asserts) are uncommitted dev artifacts — not deployed, not part of the two-file app.

---

## How to run locally

```bash
python server.py
# then open http://localhost:8000
```

Optional `.env` next to `server.py` (loaded on startup):

```
JIRA_BASE_URL=https://freezingpointllc.atlassian.net
JIRA_EMAIL=you@example.com
JIRA_API_TOKEN=...
TOKEN_SECRET=<long random hex>     # signs auth tokens. If absent, a secret is persisted
                                   # to .token_secret next to server.py (shared across
                                   # workers, survives restart). Set explicitly in prod.
CORS_ORIGINS=https://flow.frazil.app   # prod leads with flow; roadmap + localhost also kept
DEBUG_TRACEBACKS=0                 # 1/true to echo Python tracebacks in 500 responses
                                   # (default off — tracebacks are always logged server-side)

# Email (Amazon SES via boto3 + EC2 instance role) — password reset + invites.
# No SMTP creds / AWS keys: SES auth comes from the instance role (matches the
# dashboard & sharebox apps). The instance role needs ses:SendEmail/SendRawEmail.
MAIL_FROM=notifications@frazil.app
AWS_REGION=us-west-2
APP_BASE_URL=https://flow.frazil.app   # base for emailed reset/invite links (canonical domain)
```

Add a team: `python server.py --new-team acme` (prints an initial admin password and forces a change on first login).

---

## Testing

There is now a backend test suite under `tests/` (pytest + FastAPI `TestClient`). It is **not** shipped to production and has no bearing on the two-file deploy.

```bash
pip install -r requirements-dev.txt   # pytest + httpx (one-time)
pytest                                 # runs tests/ (scoped via pytest.ini)
```

How isolation works (see `tests/conftest.py`):
- `server.py` reads `TENANTS_DIR` from the `FRAZIL_TENANTS_DIR` env var (default `/data/tenants`). The suite points it at a throwaway temp dir **before** importing `server`, because `boot()` runs at import time. Real tenant data is never touched.
- `TOKEN_SECRET` is pinned and Jira creds are blanked in `conftest.py` before import.
- Each test gets a fresh uniquely-named team. Role-gating/business-logic tests mint tokens directly via `server.create_token(...)` to skip the login rate limiter; the login flow itself is covered in `test_auth.py`.

Current coverage (`tests/`, 2,254 tests in ~215 files as of 6.62.96, all green; the list below is the original core, and most features since have their own `tests/test_<feature>.py`): liveness; auth + role gating + login rate limit; the `testWeeks >= dueWeeks` 422; `parallelResources` rounding (create *and* update) + active-status lock; config `VALID_KEYS` allowlist + `/api/all` shape; capacity overrides (upsert/validation/ceiling/batch/delete/effective resolution); planning sessions (lifecycle, payload validation, and atomic commit applying Review/Sprint/Release/deferral status changes through the config-driven status-flag maps); and the `/beta` server surface — boards/sprints/releases endpoints + validation, attachments (size guard, filename/key shaping, auth, record/list/delete), notifications (mention/assign/status/comment generation, self-suppression, mark-read, watch/unwatch, per-user privacy, and the watchers-survive-a-full-blob-PUT regression guard), the **`richTextEditor`** flag (default-on, admin-gate, presence-only migration), **comment threads** (`parent_id` + root normalization, reply-notifies-parent self-suppressed, mention-in-reply, cascade delete), and the **natural `item_key` List sort** (asc/desc order + correctness across pagination). Extend it when you touch those areas. Run `pytest` before any deploy.

Frontend-only behavior (the Tiptap editor, sanitizer allowlist, node round-trips) has no pytest coverage — it was verified headlessly during the build via jsdom + the pinned packages (a throwaway harness, not committed). Re-verify node round-trips that way when changing the editor.

Not yet covered: Jira sync (would need HTTP mocking of `urllib`), recurrence spawning, plain comments/activities, and the S3 attachment happy-path (needs live creds/mock — the feature is live now, but the upload round-trip still isn't exercised in tests). Good next targets.

---

## PWA (installable standalone app)

The app is an installable PWA. To preserve the two-file deploy, **all PWA assets are served as FastAPI routes** (no static files):

- `GET /manifest.webmanifest` — web app manifest (`_PWA_MANIFEST` dict in `server.py`)
- `GET /sw.js` — service worker (`_PWA_SW_TEMPLATE`; `__APP_VERSION__` is substituted at request time so the cache name tracks `APP_VERSION`)
- `GET /icon-192.png`, `/icon-512.png`, `/apple-touch-icon.png` — PNG bytes base64-embedded in the `_PWA_ICON_*_B64` constants

`roadmap.html` links the manifest + apple/theme-color meta tags in `<head>`, and registers `/sw.js` at the end of the single `<script>` block.

**Caching strategy (deliberate):** network-first for the app shell / navigations so a `roadmap.html` deploy goes live immediately (consistent with "HTML changes need no restart"); cache-first only for our own icons/manifest; **`/api/*` is network-only** — there is no offline data layer (it would conflict with the server-validated planning/snapshot conflict model). Don't make the service worker cache API responses without a deliberate redesign.

**Page loads bypass the worker (SW-NAV-OFF-1, replaces BOOT-STUCK-1's offline copy):** the worker returns early for `req.mode === 'navigate'` - the browser loads the page itself and there is no saved copy of `/`. Passing the 2.8 MB page through the worker could leave its download hanging for good (2026-11-18: a tab stuck with readyState "loading" and ~7% of the page, controlled by the worker), most often right after a deploy when the new worker takes over mid-download. Flow has no offline use, so nothing was lost; icons + manifest are still cached (installable). `root()` / `spa_catch_all` still send `X-Flow-Shell: 1` (harmless). The "Loading data..." overlay is in the page markup from the start; an inline watchdog right after it (`_frzLoadWatch`, re-armed by `showLoading`) shows "This is taking longer than usual" + Reload after 15s (Reload unregisters the worker first).

**Start-up trace (HANG-PROBE-1/2, kept on by J.R.):** the inline script after the overlay writes each start-up step to localStorage `frazil_boot_trace` (`window._frzMark`), plus a call stack sampled at most every 250ms from hot functions (Date setDate/toISOString/getDay, esc, the shell's `_call`/`_val`...) until the page settles 10s after it is shown (pagehide, the login screen and the set-password screen settle too). A load that never settled is POSTed by the next signed-in load (before its `/api/all`) to `POST /api/client-log`, which only logs: read it with `sudo journalctl -u roadmap | grep client-log`. A frozen tab (Chrome "Page Unresponsive") cannot run the 15s watchdog and DevTools cannot attach to it, which is why this exists. It found PLAN-ACTS-LOOP-1: `_ensureOpenActs` resolved at once while the open-activity request was in flight, so the Planning board's "repaint when it lands" looped forever on a cold load; it now returns the request in flight (`_openActsPromise`) and its callers repaint only once `_openActs` is set.

**Regenerating icons (BRAND-ICONS-1):** the PNGs live in `design/brand/` (`flow-mark-1024.png` master, `flow-mark-128.png`, `favicon.png` 64px tuned for tab size, `icon-192/512.png` + `apple-touch-icon.png` opaque full squares, never transparent corners, because a home screen paints them black; 192/512 are `any maskable` in the manifest, PWA-ICON-BLEED-1). `python tools/brand_icons.py embed` writes them into `server.py` (`_FAVICON_B64`, `_PWA_ICON_*_B64`, `_FLOW_MARK_PNG`) and `roadmap.html` (`FLOW_LOGO_MARK`, the two `img.flow-wall-mark`) in place; re-running it changes nothing. `python tools/brand_icons.py build <art.png>` rebuilds the PNGs from the 2026-12 source art (kept outside the repo, see the tool's docstring); a designer's vector export can replace that step. Pillow + numpy are **dev-only**, NOT runtime dependencies. Run the JS/Python syntax checks after. Deploy is still just `scp server.py roadmap.html`.

---

## Microsoft sign-in + Companies (SSO-COMPANY-1)

Plan + decisions: `design/sso-company-plan.md`. A **Company** sits above Organizations and holds one Microsoft Entra setup shared by its Orgs.
- **Companies file** `COMPANIES_FILE` (env `FLOW_COMPANIES_FILE`, default `/data/flow-companies.json`, next to the tenants dir): `{"companies":[{"id","name","domains":[...],"orgs":[...],"entra":{"tenantId","clientId","certKey","certThumbprint","certExpires"}}]}`. Read by `_companies()` (mtime cache). Missing/unreadable = no Companies = no Microsoft sign-in (fail closed). An Org belongs to the first Company that lists it. Edited on the server by the operator; Admin > System shows a read-only Company section (`GET /api/sys/companies`, `SYS_STATUS_USERS` only, never the key).
- **Certificate, not a secret** (the tenant blocks client secrets): the private key lives on the box (`/opt/roadmap/sso/frazil-key.pem`, mode 600, never in git); `_sso_client_assertion` signs a 5-minute RS256 JWT (`x5t` = SHA-1 thumbprint) with **`cryptography`** - the one library added for this, imported lazily (missing = only Microsoft sign-in off).
- **Flow**: `GET /api/auth/sso/microsoft/start?email=` (domain -> Company; `?team=&silent=1` for the daily check, `prompt=none`) -> Microsoft (code + PKCE, signed state/nonce/verifier in the httpOnly `frazil_sso` cookie, path `/api/auth/sso`) -> `GET .../callback` (redeems the code with the assertion; checks tid, issuer, audience, nonce, expiry - the ID token comes straight from the token endpoint over TLS so no JWT library) -> `/?sso=done` with a 5-minute `frazil_sso_done` cookie -> the page POSTs `/api/auth/sso/finish` (`{team}` when it returned `{"pick": [...]}`) for the same session shape as `/api/login`. Errors land on `/?sso_error=domain|noaccount|signin|state|config|microsoft`. `_SSO_AUTHORITY` (env `FLOW_SSO_AUTHORITY`) exists only so tests/harnesses can fake Microsoft.
- **Matching** (`_sso_match`): every Org of the Company; a user already linked (`entraOid` = the token's `oid`), else an unrevoked, unlinked user whose email or username is one of the token's addresses (`preferred_username`, `email`, `upn`) - that first sign-in LINKS them (`entraOid`, `entraLinkedAt`, audited `sso:link`) and drops their password (except the built-in admin). Never creates users; never crosses Companies. `ssoAt` stamps each pass.
- **Rules**: `entraOid`/`entraLinkedAt`/`ssoAt` are server-owned on the user record (the users PUT keeps them from the stored record and never takes them from the client). A linked non-builtin user gets 409 at the password form and is skipped by Forgot password (`_sso_is_linked`). Outside people (contributors, other domains) are untouched. `require_auth` returns 401 `"SSO_RECHECK"` when a linked user's `ssoAt` is over a day old; the client (`API._check` -> `_frzSsoRecheck`) silently goes back through Microsoft. `/api/all` users carry yes/no `microsoft` + `pending` (never the oid/hash; the Users list badges) - stripped again on save.
- **Add User "Signs in with Microsoft"** (shown when `/api/all` `ssoDomains` is non-empty; picked automatically for an email on one of those domains until the admin changes the mode): creates the user with no password, then `POST /api/users/{u}/sso-welcome` (admin; email must be on the Company's domains) stamps server-owned `ssoInvitedAt` and emails how to sign in (best-effort, `{sent}`). `/api/all` users get `msInvited`; the Users list shows "Microsoft (invited)" until their first Microsoft sign-in links them.
- **Switch to a password / Use Microsoft (SSO-UNLINK-1)**: the Users list's broken-link button on a Microsoft user (linked or invited; admin, never yourself) calls `POST /api/users/{u}/sso-unlink`: clears the link + invite, sets server-owned **`ssoOff`** (`_sso_match` never links an `ssoOff` user by email, so their next Microsoft sign-in gets "no account"), and bumps `tokenGen` (signs them out everywhere - the undo for a link to the wrong account). A non-builtin user is left with no password; the page offers to email a setup link. A `ssoOff` user with a company email gets a Microsoft-logo button that calls `sso-welcome`, which clears `ssoOff`, marks them invited and emails "Sign in to Frazil Flow with Microsoft". The users PUT keeps `ssoOff` and **`tokenGen`** from the stored record (before this, any admin save reset `tokenGen` to 0 and revived signed-out sessions).
- Not built yet: Company People (one person across Orgs; parked - only J.R. is in several Orgs), multi-tenant consent for a second Company.

## Auth emails: password reset & user invites (Amazon SES via SMTP)

Self-service password management, sent through SES via **boto3 + the EC2 instance IAM role** — the same pattern as the `dashboard` and `sharebox` apps (no SMTP creds, no stored AWS keys). `boto3` is the one allowed runtime dependency beyond the stdlib here, justified by fleet consistency + role-based auth (it's lazily imported, so server.py still loads without it in dev/test). Config via `MAIL_FROM` / `AWS_REGION` / `APP_BASE_URL`; **degrades gracefully** when boto3 is absent (forgot-password no-ops, `send-invite` → 503) or the role lacks SES permission (`send-invite` → 502 with the SES error).

- **Users have an `email` field** (admins populate it). Emails are validated + **unique per team**, because **login accepts username *or* email**.
- **Reset/invite tokens** reuse the HMAC signing infra (`make_password_token` / `decode_password_token`) and are **bound to the user's current password hash** → single-use (a link dies once the password is set/changed). No DB table.
- Endpoints: `POST /api/forgot-password` (public, rate-limited, **uniform response** — no email enumeration), `POST /api/reset-password` (sets pw via token), `POST /api/users/{username}/send-invite` (admin → emails a 7-day setup link; reset links are 1 hour).
- Frontend: "Forgot password?" on the login wall; a `?pwtoken=…` set-password screen (handled first thing in `boot()` via `checkPasswordTokenParam()`); Add-User offers **"Set password now" vs "Email a setup link"**; per-user mail button re-sends a link; a **pending** badge marks users with no password yet.
- New-user "send link" path creates the user with **no password** (a pending account that can't log in until the link is used), then calls `send-invite`.

---

## Tech stack & dependencies

- **Backend:** FastAPI, uvicorn, gunicorn, sqlite3 (stdlib), `urllib.request` for Jira HTTP calls. No `requests`, no SQLAlchemy, no ORM — keep it that way unless we have a real reason to change.
- **Frontend:** Vanilla JS + CSS in one HTML file. No frameworks, no React, no build step. SVG icons inline.
- **DB:** SQLite, one file per team at `/data/tenants/{team}/roadmap.db`. WAL mode.
- **Auth:** Custom HMAC-signed tokens (not JWT). See `ARCHITECTURE.md`.
- **Jira:** Atlassian Cloud REST API v3, hand-rolled HTTP via `urllib`.

---

## Repository layout

```
.
├── server.py            # FastAPI backend, all routes, DB, auth, Jira
├── roadmap.html         # Entire frontend (HTML/CSS/JS)
├── .env                 # local secrets, NOT committed
├── CLAUDE.md            # this file
├── ARCHITECTURE.md      # deep reference
├── DEPLOYMENT.md        # EC2/Caddy/systemd operations
└── /data/tenants/<team>/roadmap.db    # per-team SQLite (created on demand)
```

---

## Working conventions (READ THIS BEFORE EDITING)

These have been hard-won across many sessions. Following them saves churn.

### 1. The HTML file is monolithic — accept it, don't fight it

`roadmap.html` is one ~38k-line file: `<style>`, the HTML body, then four inline `<script>` blocks (the classic app first, the Flow shell after it). We've discussed splitting it; the consensus is **don't** unless we're doing a full SPA rewrite. Splitting buys ergonomics only, costs the deploy simplicity, and risks breaking working code with no test suite.

When editing, navigate by searching for function names (`function renderKanban`) or DOM ids (`id="capCalModalBg"`).

### 2. Make targeted edits, not whole-file rewrites

Both files are large. Use the Edit tool with enough surrounding context to make the match unique. Never overwrite the whole file unless you really need to (e.g., a major refactor).

When patching programmatically (a Python script run from the shell), keep each file's line endings: `roadmap.html` and `server.py` are LF, `CLAUDE.md` and the tests are CRLF. Open with `io.open(path, encoding='utf-8', newline='')` and write back the same way, then check `git diff --stat` only shows the lines you meant to change. Always run the syntax checks after:

```bash
# Python
python -c "import ast; ast.parse(open('server.py', encoding='utf-8').read()); print('server.py OK')"

# JS: roadmap.html has 4 inline <script> blocks; check each one.
# There is no node on PATH here; VS Code's Electron runs as node.
python - "$TEMP/claude/jschk" <<'EOF'
import re, sys, os
os.makedirs(sys.argv[1], exist_ok=True)
c = open('roadmap.html', encoding='utf-8').read()
for i, b in enumerate(re.findall(r'<script>(.*?)</script>', c, re.DOTALL)):
    open(f'{sys.argv[1]}/b{i}.js', 'w', encoding='utf-8').write(b)
EOF
for f in "$TEMP"/claude/jschk/b*.js; do
  ELECTRON_RUN_AS_NODE=1 "/c/Users/JRFrisby/AppData/Local/Programs/Microsoft VS Code/Code.exe" --check "$f" && echo "$(basename "$f") OK"
done
```

The portal pages' script lives in `server.py` (server-rendered); check it the same way when you change it.

### 3. Status semantics are config-driven — never hardcode status names

Status names are per-team configurable. Behavior is driven by boolean flag maps stored in the `config` table:

- `statusIsActive` — counts toward capacity, locks parallelResources edits
- `statusIsTerminal` — completed; excludes from active counts
- `statusIsDefault` — exactly one true; default for new items
- `statusIsDeferred` — exactly one true; assigned when an item is deferred in a planning session
- `statusIsReleased` — exactly one true; triggers FF pull from Jira hierarchy
- `statusIsApproved` — exactly one true; set by Review planning sessions
- `statusIsTesting` — exactly one true; the "in testing" phase

Never write `if status == "In Progress"`. Always resolve through the flag maps. Helpers exist on both server (inside `commit_planning_session`) and client (`getDefaultStatus()`, `getDeferredStatus()`, `isActiveStatus()`, etc.).

### 4. Items (`projects` table) are JSON blobs

The `projects` table is literally `id INTEGER PRIMARY KEY, data TEXT`. The full item is JSON-serialized into `data`. This means:

- You cannot SQL-index individual fields.
- `get_all` (`GET /api/all`) returns everything for the team in one shot; the frontend keeps it in memory in `projects[]`.
- "Items" and "projects" are the same thing in this codebase — historical naming. The actual project/product (Fraznet, HubSpot, etc.) is a separate config key called `products`, **displayed in the UI as "Space"** (TERM-1 renamed the label "Project" → "Space"; the stored field/key stay `product`/`products`). The tenant (config/DB `team`, `X-Team`) is **displayed as "Organization"** (TERM-1); the identifier stays `team`. The grouping field (blob `dev`, config `developers`, DB column `owner`, saved-view key `devs`, user field `ownerFilter`) is **displayed as "Team"** (TERM-3 renamed the label "Owner" → "Team"; every identifier stays). So "Team" the label is a different thing from "Organization" the tenant and from `team` the identifier - three distinct concepts sharing the string.

### 5. The Jira sync is forward-only and change-gated

Jira → roadmap status sync **never regresses status**. It only advances. It tracks two per-item dicts to avoid re-processing:

- `jiraLastKnownStatus[ticket]` — the last Jira status we successfully consumed
- `jiraSyncSkipped[ticket]` — a Jira status we declined (because it would regress); we won't reprocess that same status again

If a Jira sync seems to not be picking up a change, those two dicts are the place to look.

Feature flags (`customfield_10064` in Jira, a label-type field) are walked across the full ticket hierarchy: ticket → epic → stories → subtasks. Result is deduped into `jiraFeatureFlags`. Manual flags live in `featureFlags`. The union is what gets shown.

### 6. Planning sessions are atomic, server-validated, server-applied

A planning session goes draft → committed (or discarded). Three types: **Review**, **Sprint**, **Release**. The frontend builds a `payload`; the server validates and applies all changes in a single DB transaction via `POST /api/planning-sessions/{id}/commit`. Validation rules live in `_validate_session_payload()`. Don't write per-item PUT loops for things a session covers — use the commit endpoint.

### 7. Capacity model

- `parallelResources` (per item) — how many resource units the item consumes during dev work.
- Phases: **Dev work** (`dueWeeks − testWeeks`) consumes `parallelResources`. **Testing** (`testWeeks`) consumes `1`. **Delay** (`revised − due`) consumes `1`.
- `parallelResources` is always rounded **up** to the nearest 0.25 (min 1.0). Done on the server in `round_up_to_quarter()` in `create_project` and `update_project`.
- `parallelResources` cannot be changed while the item is in an active status — server returns 422.
- Per-owner per-day overrides live in the `capacity_overrides` table. Defaults come from the `ownerCapacity` config key.

### 8. Test period cannot equal or exceed time estimate

`testWeeks >= dueWeeks` returns HTTP 422 on PUT. Enforce on the client too; don't bypass on the server.

### 9. Parent/child vs requires/dependent are different things

- **Parent / child** = organizational containment (an epic and its work items). No date relationship. A parent is a label, not a scheduling constraint.
- **Requires / dependent** = scheduling. Item B requires item A — A must happen before B (or alongside, if `parallel` is set on the requirement).

An item can only have one of these two relationships — enforced in the UI via mutual exclusion when picking "Parent Item" or "Depends On" in the item modal.

### 10. Roles

- `viewer` - read-only EXCEPT they may create and edit their own comments (VIEWER-COMMENT-1 / COMMENT-EDIT-1). Cannot see Planning view. Kanban hidden from this role. Clicking a Gantt bar opens the read-only Item Page instead of the edit modal.
- `editor` — can create/update projects, capacity overrides, planning sessions. Time/date fields are read-only for editors when the item is in an active status. Editors can be **owner-scoped** via the per-user `ownerFilter` field (see below).
- `admin` — everything, plus config edits, user management, deletes.

Routes are gated with `Depends(require_role("admin", "editor"))` or similar. Never rely on the frontend to enforce a role — every state-changing endpoint must have a server-side `require_role`.

**Owner-scoped editors:** a user record can carry `ownerFilter: "<owner name>"`. When set on an editor, the UI scopes their view to items they own, locks the owner field in the edit modal, and shows a 📌 badge. This is UI-only scoping — server enforcement is by role, not by ownerFilter.

**The "primary admin" rule:** only the builtin admin user (the one created at team init) can change other admin users' passwords via `POST /api/users/{username}/password`. This is checked inside the endpoint, not in `require_role`.

**`assignee` is a USERNAME, and is normalized server-side (ASSIGNEE-NORMALIZE, 6.11.1).** The item field `assignee` is username-keyed everywhere - list/group/filter, contributor scope, notifications, and owner-pod bucketing all key off it (owner is the separate `dev` field). Every in-app picker writes `value=u.username` and renders `displayName(username)` for humans; never store a display name in `assignee`. Two write paths could still slip a display name in (JSON import inserts blobs verbatim; a direct API write), so `_resolve_assignee(c, value, users=None)` runs at all three write chokepoints (`create_project`, `update_project`, `bulk_import`) and heals it: a known username is kept, an *unambiguous* display-name match is rewritten to that username (case/whitespace-insensitive), and a blank/unknown/*ambiguous* value is left unchanged (never guess between two people, never destroy an unresolvable assignment). This exists because a legacy migration once stored ~425 items as the display name "Jake Smith" instead of `jacob.smith`, producing two phantom assignee buckets. Do not add a new path that writes a display name into `assignee`, and keep new assignee-writing code flowing through these chokepoints.

### 11. XSS — always escape user content

The server-rendered audit log at `/audit` uses `html.escape()` on every dynamic value. Past XSS issues lived there. In the frontend, use the `esc()` helper before injecting into `innerHTML`.

### 12. Don't break the API surface

The frontend assumes:
- `GET /api/all` returns `{projects, config, activities, ...}` in one call
- `PUT /api/config/{key}` for any of the keys in `VALID_KEYS` (server.py line ~7105)
- Token comes back from `POST /api/login`; client stores it as `frazil_token` in `localStorage` and sends `Authorization: Bearer <token>` and `X-Team: <team>` on every request

If you're tempted to "improve" the API shape, check the frontend first — a lot depends on these contracts.

### 13. The Item Page is a separate UX surface from the modal

There are two ways to view an item:

- **Edit Modal** — opened by clicking a Gantt bar / Kanban card as admin or editor. Lightweight, focused on edits. JIRA quick-add and a compact notes field are here.
- **Item Page** — opened as `/?item={id}` (bookmarkable, shareable) or by clicking from a viewer's session. Full-screen overlay with Schedule card, JIRA tickets with live status, Dependencies, Activity history, Comments thread, Admin Controls. Pushes into `history.pushState`, restores on back button via a `popstate` handler.

Same data, same permission rules. If a field is read-only in the modal for a given role, it must be read-only on the Item Page too. Comments live on the Item Page only — not the modal. The "external link" icon next to the item name in the modal opens the Item Page in a new tab.

`checkItemPageParam()` runs on boot to handle deep links.

### 14. Recurrence is a single string field, not multiple flags

Item field `recurrence` is a string: `"none"` | `"weekly"` | `"biweekly"` | `"monthly"`. There is no separate `recurring` boolean. `recurrence === "none"` means non-recurring; anything else means recurring with that cadence.

Related fields:
- `syncChildren: bool` — for recurring items with a linked Jira ticket, pull Jira sub-issues into hidden roadmap children.
- `recurrence_parent: <pid>` — back-reference on a spawned occurrence to its predecessor in the chain.

When a recurring item becomes terminal, `POST /api/projects/{pid}/recur` spawns the next occurrence (exactly one: the successor check repeats under the write lock). A recurring item whose due date has come (a weekend due date counts from the Monday after) is released by the SERVER - `run_recurring_release` on the `--sync-jira` timer sets the Released status + `releaseDate` = due and spawns the next cycle (Stage 2 D4; it used to run in every open tab). New start = previous start + period (NOT today). The new item gets the team's `statusIsDefault` status, NOT a hardcoded "Planned". Children are NOT carried forward - they're pulled fresh from Jira after a new ticket is linked.

### 15. CSV import (HubSpot) lives in Admin → Data

The Admin Panel has a **Data** tab. It contains JSON export, JSON import, and CSV import (HubSpot Projects format). The CSV importer maps HubSpot fields to roadmap fields:

| HubSpot field | Roadmap field |
|---|---|
| `Name` | name |
| `Record ID` | `hubspotId` (used for duplicate detection) |
| `Pipeline Stage` | status (mapped through a status table) |
| `Owner` | owner (matched to existing developers; falls back to default) |
| `Start date` | start |
| `Target due date` | due (also computes dueWeeks) |
| `Close date` | releaseDate (if completed) |

The importer is a 3-step modal: Upload → Preview (shows new vs duplicate in green/amber) → Result. Duplicates are detected by name (case-insensitive) AND `hubspotId`; matches are skipped. The pipeline-stage mapping is hardcoded in the frontend — extend it there to support other CSV sources.

### 16. Saved Views, dark mode, and view persistence

**Saved Views** — accessible from the hamburger menu. Two system views (`My Work`, `At Risk`) plus user-created custom views. Stored in `localStorage` under key `frazil_saved_views_<username>` (per-user, not server-side). A view captures all dropdown filters, date range, view mode, group-by, and search term. Default view applies automatically on login.

**Dark mode** — toggle in the hamburger menu. Stored in `localStorage.frazil_dark_mode` (`'1'` or `'0'`). Default is light; falls back to OS `prefers-color-scheme` if unset. Implemented as `body.dark-mode` class with CSS variable overrides — `--bg`, `--surface`, `--surface2`, `--border`, `--row-sep`, `--text`, `--muted`, `--accent`, `--accent2`, `--today-line`. All custom components must reference the variables, not hard-code colors, or they'll break in dark mode.

**View mode** (Gantt / Kanban / Planning / Dashboard) is in `sessionStorage.frazil_view`. The select order in the UI is fixed: Gantt → Kanban → Planning → Dashboard.

### 17. Frontend storage keys — full inventory

`localStorage` (persistent):
- `frazil_token` — bearer token
- `frazil_rm_session` — `'1'` if logged in
- `frazil_rm_user` — username
- `frazil_rm_role` — `'viewer'`/`'editor'`/`'admin'`
- `frazil_rm_team` — current team slug
- `frazil_rm_login_ts` — login timestamp (ms)
- `frazil_dark_mode` — `'1'`/`'0'`
- `frazil_saved_views_<username>` — JSON array of saved views
- `frazil_default_view_<username>` — id of the default view

`sessionStorage` (per-tab):
- `frazil_view` — current view mode

The `SK` constant at the top of the script enumerates the older session keys: `const SK = { session:'frazil_rm_session', team:'frazil_rm_team' };`. New code should follow the `frazil_*` naming convention.

### 18. Jira description sync uses ADF

Jira REST API v3 requires Atlassian Document Format (ADF — a JSON node tree) for description updates, not plain text or HTML. The frontend `notesToADF(html)` helper converts the rich-text notes (HTML) to ADF: strip tags, decode entities, convert `<br>`, `<p>`, `<li>` to newlines/bullets, wrap each paragraph in an ADF paragraph node.

Pushing notes to Jira goes through `PUT /api/jira/issue/{key}` with `{ fields: { description: <ADF> } }`. The server passes this through to Jira's PUT endpoint. ADF parsing (Jira → roadmap, for display) is in `adf_to_text()` in `get_jira_issue`.

---

## Common tasks

### Add a new endpoint

1. Decide the role gate (`admin` only? `admin` + `editor`?).
2. Add the route in `server.py` near related routes (Jira routes are clustered, planning routes are clustered, etc.).
3. Use `auth: dict = Depends(require_role(...))` and read `auth["team"]`, `auth["username"]`.
4. Wrap DB access in `with db(team) as c:` — the helper handles commit/rollback.
5. Call `write_audit(team, "action", username, pid, name, changes=...)` for any mutation worth tracking.
6. Frontend: add a method to the `API` object near `const API = {` (~line 3145 in roadmap.html) — it handles the auth header and X-Team automatically.

### Add a new config key

1. Add the key name to `VALID_KEYS` in `server.py` (the `PUT /api/config/{key}` allowlist).
2. Add the default in the `defaults` dict inside `init_team_db()`.
3. Also add the key in `_migrate_config_keys()` so existing team DBs get backfilled on next boot.
4. Frontend: declare the variable at module top (near `let ownerCapacity = {}`), load it in `boot()` from `data.config`, and persist with `API.putConfig(key, value)`.

**Current `VALID_KEYS`** (the `PUT /api/config/{key}` allowlist, `server.py` ~line 7105; the list below is partial, read the code for the full set):
- **Shared lists:** `developers`, `statuses`, `delayReasons`, `products`, `users`, `types`, `departments`, `changeReasons`, `deferReasons`
- **Capacity & scheduling:** `ownerCapacity`, `typeScheduled`
- **Status flags** (config-driven, see rule 3): `statusIsActive`, `statusIsTerminal`, `statusIsDefault`, `statusIsDeferred`, `statusIsReleased`, `statusIsApproved`, `statusIsTesting`, `statusIsBlocked`
- **Conflict ignores:** `statusIgnoreConflicts`, `typeIgnoreConflicts`, `productIgnoreConflicts`
- **Jira:** `jiraEnabled`, `jiraSyncConfig`, `jiraProjectMapping`, `jiraStatusMapping`, `jiraTypeMapping`
- **Editor:** `richTextEditor`

> `boards`, `sprints`, and `releases` are config-table-backed too but are **NOT** in `VALID_KEYS` — they have dedicated endpoints (`GET/PUT /api/boards|sprints|releases`), not the generic config route.

### Add a new status flag (e.g. `statusIsX`)

1. Add to `VALID_KEYS` and `init_team_db` defaults `{}` and `_migrate_config_keys`.
2. Add a `let statusIsX = {}` at the top of the script in `roadmap.html`.
3. Load it from config in `boot()`.
4. If the rule is "exactly one true" (like Default/Deferred/Released), enforce it in the admin status editor and on save.
5. Use the flag map everywhere, never the literal status name.

### Registration lists (keep in sync when adding a view or an item field)

Some behaviors are driven by lists that must be updated together, and the trap is that they do not all have the same default. Two kinds:

- **Allowlists (default = EXCLUDE).** Forgetting one means a thing silently does not appear / is not handled. Adding a **view** touches several: `IC` (icons), `CFG`, `VIEW_LABEL`, the rail entry, the route regex + `setView` dispatch + self-render exclusions in `navigate`/`routeFromLocation`/`popstate`, the view hide-lists, and the **`#frzContent` re-parent list** (a static `<body>`-child view container that is not re-parented paints *behind* the shell - see the Reports 5.4.2 fix). Adding a **config key** touches the five sites in "Add a new config key" above. Adding an **item-page card** touches `_frzOrderMain`.
- **Blocklists (default = INHERIT/INCLUDE) - the dangerous kind.** `spawn_recurrence`'s **`RECURRENCE_SKIP_KEYS`** (server.py) drops fields when copying a parent blob into a new occurrence; anything *not* listed is silently carried into every recurrence child. This is the opposite default from `update_project`'s **`SERVER_OWNED_FIELDS`** force-restore allowlist, and the two lived far apart, which is how Ship C's measurement timestamps ended up in one but not the other (fixed 5.4.4). A new **server-owned item field** must be decided for BOTH: added to `SERVER_OWNED_FIELDS` (so a client PUT can't forge/wipe it) AND either dropped in `RECURRENCE_SKIP_KEYS` or justified on `RECURRENCE_INHERITED`. The `test_recurrence_inheritance` invariant enforces exactly this, so the omission fails a test instead of shipping.

### Modify items (server-side)

Items are JSON blobs in `projects.data`. The pattern is always:

```python
with db(team) as c:
    row = c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()
    if not row: raise HTTPException(404, "Item not found")
    p = json.loads(row["data"])
    # ... modify p ...
    c.execute("UPDATE projects SET data=? WHERE id=?", (json.dumps(p), pid))
```

### Run a Jira sync

- Per-item pull: `POST /api/jira/pull/{pid}`
- The Org's whole sync (linked items, pull + refresh, release dates, resolved-by): `POST /api/jira/sync-now` (the Admin > Jira "Sync now" button) - the same job the `--sync-jira` timer runs (`run_jira_sync`). `/api/jira/pull-all` and `/api/jira/pull-now` are its two steps, kept for manual use; nothing in the page calls them.
- Child sync for recurring items: `POST /api/projects/{pid}/sync-children` (driven by `syncChildren: true` on the item)

---

## What I should NOT do unprompted

- Don't migrate to PostgreSQL.
- Don't split the HTML file into separate JS modules.
- Don't add a build step (no Vite, no esbuild, no webpack).
- Don't introduce a frontend framework (no React, Vue, Svelte, HTMX).
- Don't add an ORM (no SQLAlchemy, no SQLModel).
- Don't change the `X-Team` header convention.
- Don't change the `Authorization: Bearer <token>` shape.
- A backend pytest suite now exists under `tests/` (see the **Testing** section). Don't add a *new* test framework (e.g. playwright/frontend e2e) unprompted — extend the existing pytest suite instead.

These are real choices we've made, not oversights. If something looks like it would benefit from one of these, flag it and ask first.

---

## Style notes

- Comments use `# ── Heading ─────...` boxes for major sections in `server.py`. Match the style for new sections.
- Server code is generally 4-space indent, type hints where convenient but not exhaustive.
- Frontend uses 2-space indent. Function names are camelCase.
- Error messages should be specific: `"Test period (3w) cannot equal or exceed the time estimate (3w)"` not `"Invalid"`.
- **No em dashes anywhere** (neither the U+2014 character nor the `&mdash;` entity), in UI copy, page text, emails, comments, or docs. Use a spaced hyphen (` - `), a colon, or reword.
- **Never render the legacy indigo accent** (`#5b4fff` / `rgb(91,79,255)` / `#7b6fff` / `#4a3de0`). Use Frazil blue `#0059A9` (dark `#2F86DE`) via `var(--accent)`/`var(--frz-accent)`.
- **Terminology by surface:** external/reporter-facing (portal, `/ticket`, `/my-tickets`, emails) says "ticket"; internal staff UI (item page, modal, Kanban, List, notifications) says "Item".

---

## Deployment cheat sheet

Full details in `DEPLOYMENT.md`. The fast version:

- Canonical domain: `https://flow.frazil.app` (Caddy 301-redirects legacy `roadmap.frazil.app` → flow, path+query preserved)
- Production host: `ubuntu@52.35.224.183` (Elastic IP), EC2 `t4g.small`, Ubuntu 24.04 ARM64
- App path: `/opt/roadmap/`
- DB path: `/data/tenants/{team}/roadmap.db` (separate EBS volume at `/data`)
- Reverse proxy: Caddy at `/etc/caddy/Caddyfile`, auto-SSL via Let's Encrypt
- Service: systemd unit `roadmap.service` running `gunicorn server:app -w 2 -k uvicorn.workers.UvicornWorker --bind 127.0.0.1:8000`
- Deploy: `scp server.py roadmap.html ubuntu@52.35.224.183:/opt/roadmap/`
- HTML changes need NO restart (Caddy reads it fresh). `server.py` changes need `sudo systemctl restart roadmap`.
- Logs: `/var/log/roadmap-access.log`, `/var/log/roadmap-error.log`, plus `journalctl -u roadmap`
