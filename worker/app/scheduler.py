"""Built-in scheduler, so the system runs without n8n. Two loops:
- cycle loop: "Search now" requests and the timed search (collect + automatic screening)
- queue loop: screening and writing you asked for in the panel, so it never waits behind a long search
Postgres advisory locks keep a second container (or n8n calling the API) from running the same work twice."""
import threading, traceback, datetime as dt
from . import db, pipeline, settings

CYCLE_LOCK, QUEUE_LOCK = 727001, 727002
_stop = threading.Event()


def next_due():
    cfg = settings.all()
    if not cfg.get("schedule_enabled"):
        return None
    last = settings.internal("last_cycle")
    if not last:
        return dt.datetime.now(dt.timezone.utc)
    return dt.datetime.fromisoformat(last) + dt.timedelta(minutes=int(cfg.get("schedule_minutes") or 30))


def _cycle_tick():
    req = db.q1("SELECT id FROM runs WHERE status='queued' ORDER BY id LIMIT 1")
    if req:
        db.q("UPDATE runs SET status='running', started_at=now() WHERE id=%s", (req["id"],))
        pipeline.cycle("manual", req["id"])
        return
    due = next_due()
    if due and due <= dt.datetime.now(dt.timezone.utc):
        pipeline.cycle("schedule")


def _loop(lock, tick, every):
    while not _stop.is_set():
        try:
            with db.lock(lock) as got:
                if got:
                    tick()
        except Exception:
            traceback.print_exc()
        _stop.wait(every)


def start():
    threading.Thread(target=_loop, args=(CYCLE_LOCK, _cycle_tick, 5), daemon=True, name="cycle").start()
    threading.Thread(target=_loop, args=(QUEUE_LOCK, lambda: pipeline.process_queue(2), 2), daemon=True,
                     name="queue").start()


def stop():
    _stop.set()
