"""PC watchdog: one alert when the heartbeat is 2 h old, one "back" when it returns.
state.json remembers which outage was already alerted. PLANNED_OFF mutes a planned one."""
import base64
import json
import os
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

LIMIT = timedelta(hours=2)
MAX_WINDOW = timedelta(days=7)  # a typo must not mute the watcher for long
ET = ZoneInfo("America/New_York")


def parse(text):
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("time has no zone")
    return t


def planned_now(planned, now):
    """planned = "start/end" pairs (ISO times with a zone), comma or newline separated."""
    for item in planned.replace("\n", ",").split(","):
        try:
            start, end = (parse(p) for p in item.split("/"))
        except ValueError:
            continue
        if start <= now <= end and end - start <= MAX_WINDOW:
            return True
    return False


def decide(beat, now, alerted_for, planned=""):
    """-> (message or None, new alerted_for). message = (title, text, ntfy priority)."""
    key = beat.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    local = now.astimezone(ET)
    if now - beat >= LIMIT:
        if alerted_for == key or planned_now(planned, now):
            return None, alerted_for
        t = beat.astimezone(ET)
        when = f"{t:%a %b} {t.day}, {t.hour % 12 or 12}:{t:%M %p} ET"
        return ("PC stopped answering",
                f"Your PC stopped answering at {when}. Check its power and internet.", "high"), key
    if alerted_for and alerted_for != key:
        night = local.hour >= 22 or local.hour < 7
        return ("PC is back", "Your PC is back.", "low" if night else "default"), None
    return None, alerted_for


def load(path):
    """Missing or broken state counts as "nothing alerted yet", so an outage still alerts."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))["alerted_for"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return value if isinstance(value, str) else None


def run(now, root, send, save_state, planned=""):
    beat = parse((Path(root) / "heartbeat.txt").read_text(encoding="utf-8"))
    old = load(Path(root) / "state.json")
    message, new = decide(beat, now, old, planned)
    print(f"age_min={int((now - beat).total_seconds() // 60)} send={message[0] if message else 'nothing'}")
    if message:
        send(*message)  # raises on failure, so the state stays and the next run retries
    if new != old:
        save_state({"alerted_for": new})


def save(state, repo, gh=subprocess.run):
    """Commit state.json through the contents API (the PC commits often, so a git push could be rejected)."""
    api = f"repos/{repo}/contents/state.json"
    body = base64.b64encode((json.dumps(state) + "\n").encode()).decode()
    for _ in range(3):
        got = gh(["gh", "api", f"{api}?ref=main", "--jq", ".sha"], capture_output=True, text=True)
        args = ["gh", "api", "-X", "PUT", api, "-f", "message=watch state", "-f", f"content={body}", "-f", "branch=main"]
        if got.returncode == 0:
            args += ["-f", f"sha={got.stdout.strip()}"]
        if gh(args, capture_output=True, text=True).returncode == 0:
            return
    raise RuntimeError("could not save state.json")


def main():
    topic = os.environ.get("NTFY_TOPIC", "")
    if not topic:
        raise SystemExit("NTFY_TOPIC unset")

    def send(title, text, priority):
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=text.encode(), method="POST",
                                     headers={"Title": title, "Priority": priority})
        urllib.request.urlopen(req, timeout=20)

    run(datetime.now(timezone.utc), Path(__file__).parent, send,
        lambda s: save(s, os.environ["GITHUB_REPOSITORY"]), os.environ.get("PLANNED_OFF", ""))


if __name__ == "__main__":
    main()
