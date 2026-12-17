# Upgrade from version 1 (server at /opt/jobhunter)

Your jobs, documents, people, CV and `.env` are kept. The database is migrated in place on first start.
Take the backup anyway: it is one command.

## 1. Copy the new zip to the server (on your Windows PC)

In the folder where `jobhunter-v2.zip` was downloaded, open a terminal (click the address bar of the Downloads
window, type `cmd`, press Enter) and run:

    scp jobhunter-v2.zip root@SERVER_IP:/opt/

## 2. Back up, then replace the files (on the server)

    ssh root@SERVER_IP
    cd /opt/jobhunter
    docker exec jobhunter-db pg_dump -U jobhunter jobhunter > /opt/jobhunter-backup-$(date +%F).sql
    ls -lh /opt/jobhunter-backup-*.sql          # must not be 0 bytes
    cp -a /opt/jobhunter /opt/jobhunter-v1      # old version, for rollback
    cd /opt && unzip -o jobhunter-v2.zip        # overwrites code; your .env is not in the zip and stays

## 3. Add the new lines to .env (optional except TZ)

    cd /opt/jobhunter
    grep -q '^TZ=' .env || echo 'TZ=Europe/Rome' >> .env
    nano .env

Compare with `.env.example` and add what you want: `ANTHROPIC_API_KEY`, `JOOBLE_API_KEY`, `REED_API_KEY`,
`TELEGRAM_BOT_TOKEN`, `IMAP_*` for email alerts. Nothing else is required.

## 4. Rebuild and start

    docker compose up -d --build
    docker compose logs -f jobhunter            # wait for "Application startup complete", then Ctrl+C
    curl -s -H "X-Token: $(grep ^WORKER_TOKEN .env | cut -d= -f2)" http://127.0.0.1:8080/api/run/status

The status call returns JSON with `"schedule_enabled": true`.

## 5. Turn off the old n8n workflow

The panel now has its own schedule. In n8n, open "Jobhunter - search every 30 min" and switch it to inactive.
(If you would rather keep n8n as the scheduler: turn off "Search on a schedule" in Settings and import the new
`n8n/workflow_jobhunter.json` instead.)

## 6. First look in the panel

1. Settings > Countries and remote: pick your countries. Save.
2. Settings > AI model: check the provider and model. Save.
3. Settings > Automatic QC: postings per search and per day. Save.
4. Sources: turn on the boards you want; paste any company careers URL under "Add a source".
5. Press "Search now".

## Rollback

    cd /opt/jobhunter && docker compose down
    rm -rf /opt/jobhunter && mv /opt/jobhunter-v1 /opt/jobhunter && cd /opt/jobhunter
    docker compose up -d jobhunter-db && sleep 5
    docker exec -i jobhunter-db psql -U jobhunter -d postgres -c "DROP DATABASE jobhunter WITH (FORCE)" -c "CREATE DATABASE jobhunter OWNER jobhunter"
    docker exec -i jobhunter-db psql -U jobhunter -d jobhunter < /opt/jobhunter-backup-YYYY-MM-DD.sql
    docker compose up -d --build
