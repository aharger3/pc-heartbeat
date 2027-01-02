"""Fake-clock tests for watch.py. Nothing is sent: every test injects its own sender."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import watch

T0 = datetime(2027, 3, 10, 15, 0, tzinfo=timezone.utc)  # last heartbeat (10:00 AM ET)
H = timedelta(hours=1)


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class World:
    def __init__(self, root, beat=T0, state=None):
        self.root, self.sent = root, []
        self.beat(beat)
        if state is not None:
            (root / "state.json").write_text(state, encoding="utf-8")

    def beat(self, t):
        (self.root / "heartbeat.txt").write_text(stamp(t) + "\n", encoding="utf-8")

    def run(self, now, planned="", send=None):
        watch.run(now, self.root, send or (lambda *m: self.sent.append(m)),
                  lambda s: (self.root / "state.json").write_text(json.dumps(s), encoding="utf-8"), planned)

    def titles(self):
        return [m[0] for m in self.sent]


def test_1h59_is_silent(tmp_path):
    w = World(tmp_path)
    w.run(T0 + timedelta(minutes=119))
    assert w.sent == []


@pytest.mark.parametrize("hours", [2, 5, 30])
def test_silence_alerts_once_with_plain_wording(tmp_path, hours):
    w = World(tmp_path)
    w.run(T0 + hours * H)
    w.run(T0 + hours * H + timedelta(minutes=15))
    assert w.sent == [("PC stopped answering",
                       "Your PC stopped answering at Wed Mar 10, 10:00 AM ET. Check its power and internet.", "high")]


def test_runs_six_hours_apart_send_one_alert(tmp_path):
    w = World(tmp_path)
    for n in range(1, 8):
        w.run(T0 + n * 6 * H)
    assert w.titles() == ["PC stopped answering"]


def test_return_says_back_once(tmp_path):
    w = World(tmp_path)
    w.run(T0 + 3 * H)
    w.beat(T0 + 4 * H)
    w.run(T0 + 4 * H + timedelta(minutes=5))
    w.run(T0 + 4 * H + timedelta(minutes=20))
    assert w.titles() == ["PC stopped answering", "PC is back"]
    assert w.sent[1][1] == "Your PC is back."


def test_second_outage_alerts_again(tmp_path):
    w = World(tmp_path)
    w.run(T0 + 3 * H)
    w.beat(T0 + 4 * H)
    w.run(T0 + 4 * H)
    w.run(T0 + 7 * H)
    assert w.titles() == ["PC stopped answering", "PC is back", "PC stopped answering"]


def test_second_outage_with_no_run_while_up_still_alerts(tmp_path):
    w = World(tmp_path)
    w.run(T0 + 3 * H)
    w.beat(T0 + 4 * H)  # came back, died again before any run saw it
    w.run(T0 + 10 * H)
    assert w.titles() == ["PC stopped answering"] * 2


@pytest.mark.parametrize("state", [None, "", "{oops", "[]", '"x"', "null", '{"alerted_for": 5}'])
def test_missing_or_broken_state_still_alerts(tmp_path, state):
    w = World(tmp_path, state=state)
    w.run(T0 + 2 * H)
    w.run(T0 + 3 * H)
    assert w.titles() == ["PC stopped answering"]


@pytest.mark.parametrize("state", [None, "{oops"])
def test_broken_state_with_pc_up_is_silent(tmp_path, state):
    w = World(tmp_path, state=state)
    w.run(T0 + timedelta(minutes=5))
    assert w.sent == []


def test_failed_send_is_retried(tmp_path):
    w = World(tmp_path)

    def boom(*_):
        raise OSError("ntfy down")

    with pytest.raises(OSError):
        w.run(T0 + 3 * H, send=boom)
    w.run(T0 + 4 * H)
    assert w.titles() == ["PC stopped answering"]


@pytest.mark.parametrize("hour_utc,priority", [(2, "default"), (3, "low"), (11, "low"), (12, "default")])
def test_back_is_quiet_at_night(tmp_path, hour_utc, priority):
    """EST: 22:00 ET = 03:00 UTC, 07:00 ET = 12:00 UTC. March 2 is before DST."""
    now = datetime(2027, 3, 2, hour_utc, 0, tzinfo=timezone.utc)
    w = World(tmp_path, beat=now, state=json.dumps({"alerted_for": "2027-03-01T00:00:00Z"}))
    w.run(now)
    assert w.sent == [("PC is back", "Your PC is back.", priority)]


def window(a, b):
    return f"{stamp(a)}/{stamp(b)}"


def test_planned_outage_is_silent_then_alerts_if_still_dark(tmp_path):
    w = World(tmp_path)
    planned = window(T0 - H, T0 + 10 * H)
    w.run(T0 + 5 * H, planned)
    assert w.sent == []
    w.run(T0 + 11 * H, planned)
    assert w.titles() == ["PC stopped answering"]


def test_planned_outage_that_ends_in_time_sends_nothing(tmp_path):
    w = World(tmp_path)
    planned = window(T0 - H, T0 + 10 * H)
    w.run(T0 + 5 * H, planned)
    w.beat(T0 + 8 * H)
    w.run(T0 + 8 * H, planned)
    assert w.sent == []


def test_future_window_does_not_mute_today(tmp_path):
    w = World(tmp_path)
    w.run(T0 + 3 * H, window(T0 + 48 * H, T0 + 60 * H))
    assert w.titles() == ["PC stopped answering"]


def test_second_window_in_list_counts(tmp_path):
    w = World(tmp_path)
    w.run(T0 + 3 * H, window(T0 - 48 * H, T0 - 40 * H) + ", " + window(T0, T0 + 5 * H))
    assert w.sent == []


@pytest.mark.parametrize("planned", [
    "garbage", "/", "2027-03-10T00:00:00/2027-03-11T00:00:00",  # no time zone
    window(T0 - H, T0 + 8 * 24 * H),  # longer than 7 days
])
def test_bad_window_is_ignored(tmp_path, planned):
    w = World(tmp_path)
    w.run(T0 + 3 * H, planned)
    assert w.titles() == ["PC stopped answering"]


def test_unreadable_heartbeat_fails_the_run(tmp_path):
    w = World(tmp_path)
    (tmp_path / "heartbeat.txt").write_text("junk", encoding="utf-8")
    with pytest.raises(ValueError):
        w.run(T0 + 3 * H)


def test_empty_topic_fails_the_run(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "")
    with pytest.raises(SystemExit):
        watch.main()


def test_save_retries_on_conflict():
    calls = []

    def gh(args, **_):
        calls.append(args)
        put = "PUT" in args
        puts = sum("PUT" in a for a in calls)
        return SimpleNamespace(returncode=1 if put and puts == 1 else 0, stdout="abc\n")

    watch.save({"alerted_for": "x"}, "o/r", gh)
    assert sum("PUT" in a for a in calls) == 2 and "sha=abc" in calls[-1]


def test_save_creates_missing_file_and_gives_up_loudly():
    calls = []

    def gh(args, **_):
        calls.append(args)
        return SimpleNamespace(returncode=1, stdout='{"message":"Not Found"}')

    with pytest.raises(RuntimeError):
        watch.save({}, "o/r", gh)
    assert not any(a.startswith("sha=") for c in calls for a in c)
