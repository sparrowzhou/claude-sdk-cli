from datetime import date
from decimal import Decimal
import json

from claude_sdk_cli.usage import Usage, day_cell, activity_calendar


def test_cumulative_cost_without_double_count_and_resume(paths):
    ledger = paths.data / "usage.jsonl"
    usage = Usage(ledger, True)
    usage.start("one", False)
    usage.record("one", 0.18, {"input_tokens": 30, "output_tokens": 5}, "r1")
    usage.record("one", 0.55, {"input_tokens": 61, "output_tokens": 7}, "r2")
    usage.record("one", 0.55, {}, "r2")
    assert [row["cost"] for row in usage.history()] == ["0.18", "0.37"]
    resumed = Usage(ledger, True)
    resumed.start("one", True)
    resumed.record("one", 0.70, {"cache_read_input_tokens": 123}, "r3")
    assert Decimal(resumed.last["cost"]) == Decimal("0.15")
    assert "Local total: $0.7000" in resumed.summary()
    assert "Cache Read: 123" in resumed.summary()


def test_missing_resume_baseline_and_reports_unknown(paths):
    usage = Usage(paths.data / "usage.jsonl", False)
    usage.start("existing", True)
    usage.record("existing", 1.5, {}, "r")
    assert usage.last["cost"] is None
    assert "Turn: unknown | Session: $1.5000" in usage.summary()
    usage.record("existing", 1.7, {}, "r2")
    assert usage.last["cost"] == "0.2"

def test_overview_calendar_lifetime_costs_and_all_sessions(paths):
    ledger = paths.data / "usage.jsonl"
    usage = Usage(ledger, True)
    full = {"input_tokens": 100, "output_tokens": 200, "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 400}
    def row(event, session, when, tokens):
        return {"id": event, "session": session, "time": when, "usage": tokens, "cost": "0.10"}
    rows = [
        row("old", "a", "2023-03-31T23:59:00Z", full),
        row("start", "b", "2023-04-01T00:00:00Z", full),
        row("leap", "a", "2024-03-01T00:10:00+01:00", full),
        row("zero", "b", "2024-03-01T01:00:00Z", dict.fromkeys(full, 0)),
        row("partial", "c", "2024-03-02T01:00:00Z", {"input_tokens": 5}),
        row("missing", "b", "2024-03-02T02:00:00Z", {}),
    ]
    ledger.touch(mode=0o600)
    ledger.write_text("".join(json.dumps(r) + "\n" for r in [*rows, rows[0]]))
    out = usage.overview({"a": "Release", "untracked": "Branch"}, today=date(2024, 3, 3))
    week = [line[5:] for line in out.splitlines() if line.startswith(
            ("Mon  ", "Tue  ", "Wed  ", "Thu  ", "Fri  ", "Sat  ", "Sun  "))]
    assert len(week) == 7
    assert week[5][0] == "█" and week[3][-1] == "█"
    assert week[4][-1] == "▫" and week[5][-1] == "?" and week[6][-1] == "·"
    assert "Apr 2023 – Mar 2024" in out
    assert "Apr 1,000" in out and "Mar 5 + unknown" in out
    assert "Lifetime tokens: 3,005 + unknown" in out
    assert "2,000  |  Release  |  a" in out
    assert "1,000 + unknown  |  Transcript unavailable  |  b" in out
    assert "not recorded  |  Branch  |  untracked" in out
    assert "Local total: $0.6000" in out


def test_overview_without_persistence_and_empty_ledger(paths):
    ledger = paths.data / "usage.jsonl"
    usage = Usage(ledger, False)
    assert "No recorded sessions." in usage.overview({})
    usage.start("sid", False)
    usage.record("sid", 0.45, {}, "partial")
    report = usage.overview({"sid": "Offline"})
    assert "Lifetime tokens: unavailable" in report
    assert "This run tokens: unknown" in report
    assert "unknown  |  Offline  |  sid" in report
    assert "Turn: $0.4500 | Session: $0.4500 | Run: $0.4500" in report
    assert not ledger.exists()

def test_calendar_intensity_boundaries():
    for tokens, symbol in [(0, "▫"), (1, "░"), (25, "░"), (26, "▒"),
                           (51, "▓"), (76, "█"), (100, "█")]:
        assert day_cell((tokens, False), 100) == symbol
    assert day_cell(None, 0) == "·"
    assert day_cell((None, True), 0) == "?"


def test_narrow_calendar_preserves_dates_without_wrapping():
    lines = activity_calendar([], date(2024, 12, 31), 28)
    assert all(len(line) <= 28 for line in lines if line.startswith(("Mon  ", "     ")))
    assert sum(line.count("·") for line in lines if line[:3] in
               ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")) == 366


def test_restart_uses_saved_turn_without_charging_current_run(paths):
    ledger = paths.data / "usage.jsonl"
    old = Usage(ledger, True)
    for sid, cost in [("a", 0.02), ("b", 0.01)]:
        old.start(sid, False)
        old.record(sid, cost, dict(input_tokens=1, output_tokens=2,
                   cache_read_input_tokens=0, cache_creation_input_tokens=3))
    fresh = Usage(ledger, True)
    report = fresh.overview({})
    assert "Last recorded turn · local history" in report
    assert "Input: 1 | Output: 2 | Cache Read: 0 | Cache Write: 3" in report
    assert "Turn: $0.0100 | Session: $0.0100 | Run: $0.0000 | Local total: $0.0300" in report
    assert "Turn: $0.0200" in fresh.overview({}, active_session="a")
    assert "No recorded turn in current session." in fresh.overview({}, active_session="new")
    assert not fresh.last and not fresh.run
