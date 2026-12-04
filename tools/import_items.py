#!/usr/bin/env python3
"""IMPORT-ITEMS-1 - add a batch of items (with parents) to one Org from a JSON spec, without touching existing items.

Admin > Data > JSON import REPLACES every item, so it can't add a batch. This adds one. First use: the IT Org's
security roadmap (2026-12-04), from a spec built outside the repo (the spec holds security details; keep it out).

  Dry run (default, no writes):  /opt/roadmap/venv/bin/python tools/import_items.py --team it --spec /tmp/x.json --actor <username>
  Apply:                         ... --commit

The spec: {"batch", "type_task", "type_project", "space", "department", "items": [{ref, parentRef, name, kind
("task"|"project"), state ("todo"|"active"|"done"|"inactive"), priority ("1"-"4"), team, start?, due?, finished?,
description (safe HTML)}]}. Parents must come before their children.

Everything is resolved against the Org's own config before anything is written, and the run stops on anything it
can't resolve exactly: statuses come from the flag maps (todo = the default status, active = the first active
status, done = the released status else the first finished one, inactive = "Inactive"), Types / Space / Department
/ Team must exist, and the assignee is the one user whose first name is the Team (left blank when not exactly one).
A finished item gets `completedAt` = its finished date, so throughput counts it on that day.

--commit backs up the Org DB (SQLite online backup, WAL-safe) to roadmap.db.import-bak-<ts>; restoring it is the
rollback. Inserts go through server._assign_item_key + server._insert_project in one transaction with one audit row.
No notifications or emails are sent (none are written). Each item carries `importBatch`, and a batch that is
already in the Org is refused, so a second run can't duplicate it. Run as the service user (ubuntu).
"""
import argparse
import datetime
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--actor", required=True, help="Flow username recorded as reporter + in the audit row")
    ap.add_argument("--commit", action="store_true")
    a = ap.parse_args()
    spec = json.load(open(a.spec, encoding="utf-8"))
    import server

    def cfg(k, d):
        return server._cfg_val(a.team, k, d)

    problems = []
    statuses = cfg("statuses", []) or []
    flag = {k: cfg(k, {}) or {} for k in ("statusIsDefault", "statusIsActive", "statusIsTerminal", "statusIsReleased",
                                         "statusIsTesting")}
    st_default = next((s for s in statuses if flag["statusIsDefault"].get(s)), None)
    st_active = next((s for s in statuses if flag["statusIsActive"].get(s) and not flag["statusIsTerminal"].get(s)
                      and not flag["statusIsTesting"].get(s)), None)
    st_done = (next((s for s in statuses if flag["statusIsReleased"].get(s)), None)
               or next((s for s in statuses if flag["statusIsTerminal"].get(s)), None))
    st_inactive = next((s for s in statuses if s.lower() == "inactive"), None)
    state_map = {"todo": st_default, "active": st_active, "done": st_done, "inactive": st_inactive}
    for k, v in state_map.items():
        if not v:
            problems.append(f"no status for '{k}' (statuses: {statuses})")
    if st_done and not flag["statusIsTerminal"].get(st_done):
        problems.append(f"'{st_done}' is not a finished status")

    def pick(label, wanted, options):
        hit = [o for o in options if o.lower() == str(wanted).lower()]
        if len(hit) != 1:
            problems.append(f"{label} '{wanted}' not found exactly once (have: {options})")
            return None
        return hit[0]

    type_names = [t.get("name") for t in (cfg("types", []) or []) if isinstance(t, dict) and t.get("name")]
    t_task, t_proj = pick("Type", spec["type_task"], type_names), pick("Type", spec["type_project"], type_names)
    space = pick("Space", spec["space"], [p.get("name") for p in (cfg("products", []) or []) if isinstance(p, dict)])
    dept = pick("Department", spec["department"], [d for d in (cfg("departments", []) or []) if isinstance(d, str)])
    devs = [d if isinstance(d, str) else (d or {}).get("name") for d in (cfg("developers", []) or [])]
    users = [u for u in (cfg("users", []) or []) if isinstance(u, dict) and not u.get("revoked")]
    if not any(u.get("username") == a.actor for u in users):
        problems.append(f"actor '{a.actor}' is not a user in {a.team} (admins: "
                        f"{[u.get('username') for u in users if u.get('role') == 'admin']})")
    team_of, user_of = {}, {}
    for t in sorted({i["team"] for i in spec["items"]}):
        team_of[t] = pick("Team", t, [d for d in devs if d])
        first = [u["username"] for u in users
                 if (str(u.get("firstName") or u.get("name") or "").split() or [""])[0].lower() == t.lower()]
        user_of[t] = first[0] if len(first) == 1 else None
    refs = set()
    for i in spec["items"]:
        if i.get("parentRef") and i["parentRef"] not in refs:
            problems.append(f"{i['ref']}: parent {i['parentRef']} must come first")
        refs.add(i["ref"])
        if i["state"] == "done" and not i.get("finished"):
            problems.append(f"{i['ref']}: finished item without a finished date")

    con = sqlite3.connect(f"file:{server.team_db_path(a.team)}?mode=ro", uri=True)
    already = con.execute("SELECT COUNT(*) FROM projects WHERE json_extract(data,'$.importBatch')=?",
                          (spec["batch"],)).fetchone()[0]
    con.close()
    if already:
        problems.append(f"batch '{spec['batch']}' is already in {a.team} ({already} items) - refusing to duplicate")

    prefix = next((p.get("keyPrefix") for p in (cfg("products", []) or []) if isinstance(p, dict) and p.get("name") == space),
                  None) or server.DEFAULT_KEY_PREFIX
    print(json.dumps({"team": a.team, "batch": spec["batch"], "items": len(spec["items"]), "statusFor": state_map,
                      "itemKeys": f"{prefix}-<next number>",
                      "types": [t_task, t_proj], "space": space, "department": dept,
                      "teams": team_of, "assignees": user_of}, indent=1))
    by_ref = {}
    for i in spec["items"]:
        depth = 0; p = i.get("parentRef")
        while p:
            depth += 1; p = by_ref[p].get("parentRef")
        by_ref[i["ref"]] = i
        dates = " ".join(x for x in (f"start {i['start']}" if i.get("start") else "", f"due {i['due']}" if i.get("due") else "",
                                     f"finished {i['finished']}" if i.get("finished") else "") if x)
        print(f"{'  ' * depth}- [{(t_proj if i['kind'] == 'project' else t_task)}] {i['name']} | {state_map.get(i['state'])} "
              f"| P{i['priority']} | {i['team']} | {dates}")
    if problems:
        print("\nSTOPPED - fix these first:"); [print(" -", p) for p in problems]
        sys.exit(1)
    if not a.commit:
        print("\nDRY RUN - nothing written.")
        return

    path = server.team_db_path(a.team)
    bak = path + ".import-bak-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    src, dst = sqlite3.connect(path), sqlite3.connect(bak)
    with dst:
        src.backup(dst)
    dst.close(); src.close()
    print("backup:", bak)
    ids = {}
    with server.db(a.team) as c:
        for i in spec["items"]:
            item = {"name": i["name"], "type": t_proj if i["kind"] == "project" else t_task, "status": state_map[i["state"]],
                    "priority": i["priority"], "dev": team_of[i["team"]], "product": space, "departments": [dept],
                    "description": i.get("description") or "", "reporter": a.actor, "importBatch": spec["batch"],
                    "importRef": i["ref"]}
            if user_of.get(i["team"]):
                item["assignee"] = user_of[i["team"]]
            if i.get("parentRef"):
                item["parent"] = ids[i["parentRef"]]
            for k in ("start", "due"):
                if i.get(k):
                    item[k] = i[k]
            if i["state"] == "done":
                item["completedAt"] = i["finished"] + "T17:00:00+00:00"
                item["createdAt"] = item["completedAt"]
            server._assign_item_key(c, item)
            ids[i["ref"]] = server._insert_project(c, item)
        server._write_audit_c(c, "import:items", a.actor, changes={"batch": spec["batch"], "created": len(ids)})
    print(f"created {len(ids)} items: ids {min(ids.values())}-{max(ids.values())}")


if __name__ == "__main__":
    main()
