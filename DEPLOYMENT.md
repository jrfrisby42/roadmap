# DEPLOYMENT.md

Production deployment and operations reference for Frazil Roadmap.

---

## Production environment

| | |
|---|---|
| Host | `ubuntu@52.35.224.183` (Elastic IP, doesn't change) |
| Domain | `https://roadmap.frazil.app` |
| Instance type | `t4g.small` (ARM64, 2 vCPU, 2 GB RAM) |
| OS | Ubuntu 24.04 LTS |
| Reverse proxy | Caddy 2.x (auto-SSL via Let's Encrypt) |
| App server | gunicorn + uvicorn workers |
| Process manager | systemd |
| App path | `/opt/roadmap/` |
| Data path | `/data/tenants/<team>/roadmap.db` (separate EBS volume mounted at `/data`) |
| Python | system python3 + venv at `/opt/roadmap/venv/` |
| SSH key | `~/.ssh/frazil-app.pem` (kept on the maintainer's local machine) |

The data lives on its own EBS volume so it survives instance replacement. Daily EBS snapshots via AWS Backup.

---

## Deploying changes

The repository has two deployable files: `server.py` and `roadmap.html`.

### Deploy via Claude

The standard workflow is to ask Claude to deploy. Variables Claude uses:

```
KEY=C:\Users\JRFrisby\.ssh\frazil-app.pem     (Windows) or ~/.ssh/frazil-app.pem (mac/Linux)
HOST=ubuntu@52.35.224.183
```

**Always back up the current file on the server before overwriting** (the prior `.bat` scripts did this — keep doing it):

```bash
ssh -i "$KEY" "$HOST" "sudo mkdir -p /opt/roadmap/bkup && sudo cp /opt/roadmap/server.py /opt/roadmap/bkup/server-$(date +%Y%m%d-%H%M%S).py"
```

### Full deploy (server.py + roadmap.html)

```bash
ssh -i "$KEY" "$HOST" "sudo mkdir -p /opt/roadmap/bkup && sudo cp /opt/roadmap/server.py /opt/roadmap/bkup/server-$(date +%Y%m%d-%H%M%S).py && sudo cp /opt/roadmap/roadmap.html /opt/roadmap/bkup/roadmap-$(date +%Y%m%d-%H%M%S).html"
scp -i "$KEY" server.py roadmap.html "$HOST:/opt/roadmap/"
ssh -i "$KEY" "$HOST" "sudo systemctl restart roadmap"
```

### Selective deploys

- **HTML only** — no restart needed. Caddy reads the file fresh on each request.

  ```bash
  ssh -i "$KEY" "$HOST" "sudo mkdir -p /opt/roadmap/bkup && sudo cp /opt/roadmap/roadmap.html /opt/roadmap/bkup/roadmap-$(date +%Y%m%d-%H%M%S).html"
  scp -i "$KEY" roadmap.html "$HOST:/opt/roadmap/"
  ```

- **server.py only** — restart required.

  ```bash
  ssh -i "$KEY" "$HOST" "sudo mkdir -p /opt/roadmap/bkup && sudo cp /opt/roadmap/server.py /opt/roadmap/bkup/server-$(date +%Y%m%d-%H%M%S).py"
  scp -i "$KEY" server.py "$HOST:/opt/roadmap/"
  ssh -i "$KEY" "$HOST" 'sudo systemctl restart roadmap'
  ```

---

## On-host operations

SSH in: `ssh -i ~/.ssh/frazil-app.pem ubuntu@52.35.224.183`

### Service control

```bash
sudo systemctl status roadmap
sudo systemctl restart roadmap
sudo systemctl stop roadmap
sudo systemctl start roadmap
sudo systemctl enable roadmap     # already enabled on boot
```

### Logs

```bash
# Application access/errors (gunicorn)
sudo tail -f /var/log/roadmap-access.log
sudo tail -f /var/log/roadmap-error.log

# systemd journal (includes startup output, crashes)
sudo journalctl -u roadmap -n 200
sudo journalctl -u roadmap -f

# Caddy
sudo journalctl -u caddy -f
```

### Reload Caddy after editing the Caddyfile

```bash
sudo nano /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

### Database

```bash
sudo sqlite3 /data/tenants/development/roadmap.db
# .tables
# .schema projects
# SELECT id, json_extract(data, '$.name') FROM projects LIMIT 10;
# .quit
```

The DB uses WAL mode. To copy it safely while the app is running, use `.backup`:

```bash
sudo sqlite3 /data/tenants/development/roadmap.db ".backup /tmp/snapshot.db"
```

### Add a new team

```bash
cd /opt/roadmap
sudo -u ubuntu /opt/roadmap/venv/bin/python server.py --new-team acme
# prints the initial admin password — capture it
```

Then share `https://roadmap.frazil.app?team=acme` with the team.

`--new-team` also **auto-updates the Litestream backup config** (if configured, see
"Continuous replication" below) so the new team's DB starts replicating immediately -
it prints `Litestream backup now covers this team.` on success. It is a silent no-op
when `LITESTREAM_FLOW_CONFIG` is not set (the `LITESTREAM_*` vars belong in
`/opt/roadmap/.env`, which `--new-team` reads). If the reload step needs root and the
command was not run with sufficient privileges, it prints the reload command to run
manually - the config file is still written.

### Background Jira sync (JIRA-SERVER-SYNC-1)

`python server.py --sync-jira` runs the background Jira sync on the server: for every Organization with
**Background Pull-Sync** enabled (Team Settings -> Jira) whose interval has elapsed, it runs the linked-item
sync (`jira_pull_all`) and then the pull (`jira_pull_now`: create new items, refresh pulled ones, sprints),
then exits. Before 6.62.0 this ran in admins' browser tabs, so nothing synced when no admin had Flow open.
The admin setting stays the control (on/off + "every N minutes", minimum 5). Each Org's last run and a short
summary are kept in `/data/tenants/<team>/jira_sync_state.json` and shown under the setting. Audit rows from
these runs carry the actor `jira-sync`.

```bash
scp tools/systemd/roadmap-jira-sync.* ubuntu@52.35.224.183:/tmp/
sudo mv /tmp/roadmap-jira-sync.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now roadmap-jira-sync.timer
systemctl list-timers roadmap-jira-sync.timer                 # next run (every 5 min)
sudo -u ubuntu /opt/roadmap/venv/bin/python /opt/roadmap/server.py --sync-jira --team development --force   # run one now
journalctl -u roadmap-jira-sync.service --no-pager | tail     # per-run results
```

Flags: `--team <slug>` limits the run to one Organization; `--force` ignores the interval. To pause it,
`sudo systemctl stop roadmap-jira-sync.timer` (or turn Background Pull-Sync off for the Organization).

**Failed runs (Release F, review M-9):** `--sync-jira`, `--send-digests` and `--send-todo-reminders` exit 1 when any step failed (an Organization whose database could not be read, a Jira pull or recurring release that threw, an email or Slack send that failed); every Organization is still tried first. systemd then marks that run failed, so `systemctl --failed` and `systemctl status roadmap-jira-sync.service` show it. A single Jira issue Flow could not read (deleted in Jira) is not a failed run. No alert is wired yet: an `OnFailure=` unit that emails is the next step if wanted.

### Weekday-morning To-do reminders (TODO-EMAIL-1)

`python server.py --send-todo-reminders` emails each user their open To-dos that are due today or overdue
(Mountain Time day, weekdays only) and, when an admin has ticked **To-do reminders** in the Organization's
Slack settings with DM delivery, sends the same list as a Slack DM. The email also carries a **"Newly assigned
to you"** section (items assigned since the previous morning email, ASSIGN-EMAIL-1) and is sent when either
section has something. Both sections are on by default per user, with a one-click off link in every email and
switches in Settings -> Notifications. Each channel sends at most once per user per day, so a re-run is
harmless. Preview without sending: add `--dry-run`.

Separately, people can opt in (default off) to an **instant email per assignment**; that is sent from the app
itself when the assignment happens, not by this timer.

The unit files live in the repo at `tools/systemd/` (this timer and the digest timer below):

```bash
scp tools/systemd/roadmap-todo-reminders.* tools/systemd/roadmap-digest.* ubuntu@52.35.224.183:/tmp/
sudo mv /tmp/roadmap-todo-reminders.* /tmp/roadmap-digest.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now roadmap-todo-reminders.timer roadmap-digest.timer
systemctl list-timers 'roadmap-*'                   # confirm the next runs
sudo -u ubuntu /opt/roadmap/venv/bin/python /opt/roadmap/server.py --send-todo-reminders --dry-run
```

`OnCalendar=Mon..Fri *-*-* 07:00:00 America/Denver` is evaluated in Mountain Time, so it follows DST.
The digest timer was documented below but never installed until 6.58.9.

### Weekly queue-health digest (IT/Ops SLA feature, Stage B)

`python server.py --send-digests` builds and emails a per-team queue-health summary (open /
overdue / SLA-breached / aged / closed-last-week + the oldest open tickets) for every team with
`digestConfig.enabled` set in Admin -> Integrations. It sends to the team's **existing** addresses
(the intake notify email gets the team-wide summary; each department's notify list gets its own
department summary) via SES + the instance role, then exits - it never starts the server. Best
effort: one recipient's failure never aborts the run. Enable/verify content with the **"Send me a
preview now"** button on the SLA/digest card (admin).

Run it on a weekly **systemd timer** (create these two units, then enable the timer):

```ini
# /etc/systemd/system/roadmap-digest.service
[Unit]
Description=Frazil Flow weekly queue-health digest
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=ubuntu
WorkingDirectory=/opt/roadmap
ExecStart=/opt/roadmap/venv/bin/python server.py --send-digests
```

```ini
# /etc/systemd/system/roadmap-digest.timer
[Unit]
Description=Weekly Frazil Flow queue-health digest (Mon 08:00 America/Denver)

[Timer]
OnCalendar=Mon *-*-* 08:00:00 America/Denver
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now roadmap-digest.timer
systemctl list-timers roadmap-digest.timer          # confirm the next run
sudo systemctl start roadmap-digest.service         # optional: fire once now to test
journalctl -u roadmap-digest.service --no-pager | tail   # see per-send results
```

The digest uses the same SES path as password-reset/invite emails, so no extra IAM is needed
(the instance role already has `ses:SendEmail`). `MAIL_FROM` / `AWS_REGION` / `APP_BASE_URL` come
from `/opt/roadmap/.env`, same as the rest of the app.

---

## Reference: systemd unit

Lives at `/etc/systemd/system/roadmap.service`:

```ini
[Unit]
Description=Frazil Roadmap
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/opt/roadmap
ExecStart=/opt/roadmap/venv/bin/gunicorn server:app \
    -w 2 \
    -k uvicorn.workers.UvicornWorker \
    --bind 127.0.0.1:8000 \
    --access-logfile /var/log/roadmap-access.log \
    --error-logfile /var/log/roadmap-error.log \
    --timeout 60
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

If the service fails right after a deploy with permission errors on the log files:

```bash
sudo touch /var/log/roadmap-access.log /var/log/roadmap-error.log
sudo chown ubuntu:ubuntu /var/log/roadmap-access.log /var/log/roadmap-error.log
sudo systemctl restart roadmap
```

---

## Reference: Caddyfile

`/etc/caddy/Caddyfile`:

```
flow.frazil.app {
    # Release C: the largest real request is a JSON import or a comment with pasted images (a few MB).
    request_body {
        max_size 10MB
    }
    encode zstd gzip          # Release E: the page is 2.8 MB raw, about 0.8 MB compressed
    reverse_proxy localhost:8000
    import common             # shared security headers (HSTS, nosniff, frame options, referrer policy)
}

roadmap.frazil.app {
    redir https://flow.frazil.app{uri} permanent
}
```

This is the shape, not a copy: the live file is the source of truth (back it up, `caddy validate`, then `systemctl reload caddy`).

Caddy automatically obtains and renews the Let's Encrypt cert. Multiple apps on the same host get additional blocks pointing at additional ports:

```
otherapp.frazil.app {
    reverse_proxy localhost:8001
}
```

---

## Adding a second app on the same host

Each app gets its own `/opt/<name>/` directory, its own venv, its own systemd unit on a unique port (8001, 8002, …), and a corresponding Caddy block. The pattern:

```bash
sudo mkdir /opt/app2 && sudo chown ubuntu:ubuntu /opt/app2
cd /opt/app2
python3 -m venv venv
source venv/bin/activate
pip install fastapi "uvicorn[standard]" gunicorn
# scp the files in, copy the systemd template, change port + service name
sudo systemctl enable app2 && sudo systemctl start app2
```

Then add a Caddy block and `sudo systemctl reload caddy`.

---

## Backups & data safety

- **EBS snapshots** of the `/data` volume run daily via AWS Backup.
- The app supports a full **Export** (JSON dump of projects + config) and **Import** from the admin UI — keep periodic exports as belt-and-suspenders.
- SQLite WAL files (`*.wal`, `*.shm`) live next to the DB; don't copy the DB without checkpointing or using `.backup`.

---

## Configuration via `.env`

`.env` lives at `/opt/roadmap/.env`. Read on startup by the inline parser in `server.py`. Variables:

| Var | Purpose |
|---|---|
| `JIRA_BASE_URL` | Atlassian site, e.g. `https://freezingpointllc.atlassian.net` |
| `JIRA_EMAIL` | Account used as the Jira API identity |
| `JIRA_API_TOKEN` | Generated at id.atlassian.com → Security → API tokens |
| `TOKEN_SECRET` | 64-char hex used to sign auth tokens. Generate with `python3 -c "import secrets; print(secrets.token_hex(32))"`. |
| `CORS_ORIGINS` | Comma-separated list of allowed origins. Set to `https://flow.frazil.app` in prod (roadmap + localhost also kept). |
| `JIRA_ORG_PROJECTS` | **Required for Jira** (Release C). Which Jira projects each Organization may use: `org:PROJ,org:PROJ2`. Unset = no Organization can use Jira (mapping saves, issue cards and new links are refused); `*:*` = all (local work and tests). Prod: `development:FRAZ`. |
| `SYS_STATUS_USERS` | Who sees Admin > System: `org:username` entries, comma-separated (Release B; a bare name matches nobody). |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | Cloudflare Turnstile for the public portal. Unset = no CAPTCHA on `/report` and the my-tickets request. |

Changing `.env` requires a service restart.

---

## Cost estimate (reference)

| Item | Monthly |
|---|---|
| `t4g.small` on-demand | ~$12 |
| 20 GB gp3 root | ~$1.60 |
| Separate /data EBS (8 GB gp3) | ~$0.65 |
| Elastic IP (attached) | $0 |
| EBS snapshots | ~$0.10 |
| Data transfer | $1–2 |
| **Total** | **~$15–17/mo** |

Reserved instance (1yr) brings the compute to ~$7.50/mo.

---

## Automated database backups (off-box → S3)

`tools/backup-dbs.sh` takes a WAL-safe hot backup (`sqlite3 .backup`) of every
`/data/tenants/*/roadmap.db`, gzips it, and uploads to
`s3://$BUCKET/db-backups/<team>/<UTC-timestamp>.db.gz`. Auto-discovers teams, so
new teams need no config change. This is the off-box insurance beyond EBS
snapshots (and complements the in-app **Admin → Data → Full Backup**, which is a
manual, per-team JSON via `GET /api/export`).

**One-time setup:**
1. **Bucket + IAM.** Use a dedicated bucket (recommended), e.g. `frazil-flow-backups`,
   and grant the EC2 instance role `s3:PutObject` on `arn:aws:s3:::frazil-flow-backups/db-backups/*`.
   (The attachments-bucket grant is prefix-scoped to `items/*`+`intake/*`, and the
   role is denied `ListBucket` — don't assume backups can reuse it; the first run
   surfaces `AccessDenied` if the policy is missing.)
2. **Install the script:**
   ```bash
   scp tools/backup-dbs.sh ubuntu@52.35.224.183:/tmp/
   ssh ubuntu@52.35.224.183 'sudo mv /tmp/backup-dbs.sh /opt/roadmap/ && sudo chmod +x /opt/roadmap/backup-dbs.sh'
   ```
3. **Verify a first run** (surfaces any IAM issue immediately):
   ```bash
   ssh ubuntu@52.35.224.183 'sudo BUCKET=frazil-flow-backups /opt/roadmap/backup-dbs.sh'
   ```
4. **Schedule (cron, every 6h):** `sudo crontab -e` →
   ```
   0 */6 * * * BUCKET=frazil-flow-backups /opt/roadmap/backup-dbs.sh >> /var/log/roadmap-backup.log 2>&1
   ```
5. **Retention:** add an S3 lifecycle rule on the `db-backups/` prefix (e.g. expire
   after 30 days). The role is denied `ListBucket`, so the script cannot prune.

**Restore:** `aws s3 cp s3://…/<team>/<ts>.db.gz .`, `gunzip`, stop the service,
replace `/data/tenants/<team>/roadmap.db`, start the service. (Test restores
periodically — an untested backup is a hope, not a backup.)

## Continuous replication (Litestream, PITR)

For near-zero-loss recovery, Litestream streams each team DB to S3 continuously with
point-in-time restore - a strict upgrade over the 6-hourly snapshot above (keep both:
the cron snapshot is a cheap independent backstop). Litestream needs **every** DB
enumerated in its config, and Flow creates a new DB file per team at runtime, so
`server.py` **generates a Flow-owned config from the tenants directory** and keeps it
current on team creation. This runs as its **own `litestream-flow` service**,
completely separate from any other Litestream config on the box (e.g. sharebox's is
never touched).

**How the config stays correct:**
- `python server.py --sync-litestream` - regenerate the config from `/data/tenants/*/roadmap.db`
  and restart the service. Run it **once** at setup (enumerates existing teams incl. the
  auto-seeded `development`/`technology`) and any time you want to reconcile with disk.
- `--new-team` calls the same sync automatically, so new teams are covered without a
  manual step.

Both are env-gated and best-effort: with `LITESTREAM_FLOW_CONFIG` unset they are no-ops.

**Config via `.env`** (`/opt/roadmap/.env`):
```
LITESTREAM_FLOW_CONFIG=/opt/roadmap/litestream-flow.yml   # path the generator writes (app-owned; no root needed to write)
LITESTREAM_S3_BUCKET=frazil-flow-backups                  # reuse the backups bucket
LITESTREAM_S3_PREFIX=litestream                           # distinct from the cron snapshots' db-backups/ prefix
# AWS_REGION reused from the SES config (default us-west-2)
# LITESTREAM_RELOAD_CMD defaults to: systemctl restart litestream-flow
```
Replicas authenticate via the **EC2 instance role** (no keys in the file), same as SES.
The generated file lists one `dbs:` entry per team → `s3://frazil-flow-backups/litestream/<team>/`.

**One-time setup:**
1. **IAM.** Grant the instance role, scoped to the Litestream prefix, `s3:GetObject`,
   `s3:PutObject`, `s3:DeleteObject`, **and `s3:ListBucket`** on
   `arn:aws:s3:::frazil-flow-backups/litestream/*` (Litestream needs ListBucket on the
   prefix - note the existing role is otherwise *denied* ListBucket, so this is an
   additive, prefix-scoped grant).
2. **`.env`.** Add the block above and `sudo systemctl restart roadmap`.
3. **systemd unit** `/etc/systemd/system/litestream-flow.service`:
   ```ini
   [Unit]
   Description=Litestream (Frazil Flow per-team DBs)
   After=network-online.target
   Wants=network-online.target

   [Service]
   Type=simple
   User=ubuntu
   ExecStart=/usr/bin/litestream replicate -config /opt/roadmap/litestream-flow.yml
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```
4. **Generate + enable:**
   ```bash
   cd /opt/roadmap
   sudo -u ubuntu /opt/roadmap/venv/bin/python server.py --sync-litestream   # writes litestream-flow.yml
   sudo systemctl daemon-reload
   sudo systemctl enable --now litestream-flow
   sudo systemctl status litestream-flow      # confirm it is replicating each DB
   ```
   Allow `ubuntu` to restart the unit without a password (so `--new-team`'s auto-reload
   works), or run `--new-team` with `sudo`; otherwise it writes the config and prints the
   reload command for you to run.

**Restore a single team (PITR):**
```bash
sudo systemctl stop roadmap
sudo -u ubuntu litestream restore -config /opt/roadmap/litestream-flow.yml /data/tenants/<team>/roadmap.db
# or point at the replica directly:
# sudo -u ubuntu litestream restore -o /data/tenants/<team>/roadmap.db s3://frazil-flow-backups/litestream/<team>
sudo systemctl start roadmap
```
Test a restore periodically - an untested backup is a hope, not a backup.
