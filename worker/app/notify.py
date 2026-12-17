"""Telegram alert after each cycle: strong new matches and broken sources. Optional."""
import os
import httpx
from . import settings


def send(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), settings.get("telegram_chat_id")
    if not (token and chat):
        return False
    r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                   json={"chat_id": chat, "text": text[:3900], "disable_web_page_preview": True})
    r.raise_for_status()
    return True


def cycle(summary):
    cfg = settings.all()
    lines = []
    bar = int(cfg.get("notify_min_fit") or 75)
    url = (cfg.get("panel_url") or "").rstrip("/")
    for j in (summary.get("screen") or {}).get("items") or []:
        if j["fit"] >= bar:
            lines.append(f"{j['fit']}%  {j['title']} at {j['company']} ({j['location']})" + (f"\n{url}/#job/{j['id']}" if url else ""))
    broken = [s["source"] for s in (summary.get("collect") or {}).get("sources") or [] if s["status"] == "error"]
    if broken:
        lines.append("Sources failing: " + ", ".join(broken))
    if (summary.get("screen") or {}).get("stopped"):
        lines.append(summary["screen"]["stopped"])
    if lines:
        return send("Jobhunter\n\n" + "\n\n".join(lines))
    return False
