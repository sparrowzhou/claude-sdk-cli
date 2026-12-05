from calendar import month_abbr
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import fcntl
import json
import os
import uuid

from .config import private_open

TOKENS = {
    "Input": "input_tokens",
    "Output": "output_tokens",
    "Cache Read": "cache_read_input_tokens",
    "Cache Write": "cache_creation_input_tokens",
}


def number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def money(value):
    return "unknown" if value is None else f"${value:,.4f}"


def total_cost(entries):
    costs = [number(row.get("cost")) for row in entries]
    known = sum((cost for cost in costs if cost is not None), Decimal(0))
    return money(known) if None not in costs else f"{money(known)} + unknown"


def token_counts(usage):
    if not isinstance(usage, dict):
        return {}
    return {key: usage[key] for key in TOKENS.values()
            if type(usage.get(key)) is int and usage[key] >= 0}


def token_total(rows):
    total = observed = expected = 0
    for row in rows:
        counts = token_counts(row.get("usage"))
        total += sum(counts.values())
        observed += len(counts)
        expected += len(TOKENS)
    return (None if expected and not observed else total), observed < expected


def token_label(rows):
    total, missing = token_total(rows)
    if total is None:
        return "unknown"
    return f"{total:,}" + (" + unknown" if missing else "")


def day_cell(counts, peak):
    if counts is None:
        return "·"
    total, missing = counts
    if missing:
        return "?"
    if not total:
        return "▫"
    return "░▒▓█"[(4 * total - 1) // peak]


def activity_calendar(rows, today, width):
    year, month = divmod(today.year * 12 + today.month - 12, 12)
    first = date(year, month + 1, 1)
    daily, monthly = defaultdict(list), defaultdict(list)
    for row in rows:
        try:
            when = datetime.fromisoformat(row.get("time"))
            if when.tzinfo is None:
                continue
            day = when.astimezone(timezone.utc).date()
        except (TypeError, ValueError, OverflowError):
            continue
        if first <= day <= today:
            daily[day].append(row)
            monthly[day.year, day.month].append(row)

    counts = {day: token_total(entries) for day, entries in daily.items()}
    peak = max((total for total, missing in counts.values() if not missing), default=0)
    monday = first - timedelta(days=first.weekday())
    weeks = (today - monday).days // 7 + 1
    pitch = 2 if width >= weeks * 2 + 5 else 1
    band_size = max(1, (width - 5) // pitch)
    lines = [f"Activity   {first:%b %Y} – {today:%b %Y} · UTC"]
    for start in range(0, weeks, band_size):
        columns = range(start, min(weeks, start + band_size))
        labels = [" "] * min(width - 5, len(columns) * pitch + 2)
        for column, week in enumerate(columns):
            week_start = monday + timedelta(weeks=week)
            week_end = week_start + timedelta(days=6)
            pos = column * pitch
            if column == 0 or week_start.day == 1 or week_start.month != week_end.month:
                label = month_abbr[min(week_end, today).month]
                if pos + 3 <= len(labels) and (pos == 0 or labels[pos - 1] == " "):
                    labels[pos:pos + 3] = label
        lines.append("     " + "".join(labels).rstrip())
        for offset, weekday in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            cells = []
            for week in columns:
                day = monday + timedelta(weeks=week, days=offset)
                cells.append(day_cell(counts.get(day), peak) if first <= day <= today else " ")
            lines.append(f"{weekday}  " + (" " * (pitch - 1)).join(cells).rstrip())
    lines.append("     Less  · ░ ▒ ▓ █  More")
    if any(missing for _, missing in counts.values()):
        lines.append("     ? incomplete usage")
    if any(value == (0, False) for value in counts.values()):
        lines.append("     ▫ recorded zero")
    if monthly:
        lines.extend(["", "Monthly tokens"])
        items = [f"{month_abbr[m]} {token_label(monthly[y, m])}" for y, m in sorted(monthly)]
        line = ""
        for item in items:
            if line and len(line) + len(item) + 4 > width:
                lines.append(line)
                line = ""
            line = f"{line}    {item}" if line else item
        lines.append(line)
    return lines


class Usage:
    def __init__(self, path, persistent):
        self.path = path
        self.persistent = persistent
        self.run = []
        self.last = None
        self.baseline = None

    def rows(self, stream):
        result = {}
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
                result[row["id"]] = row
        return list(result.values())

    def history(self):
        if not self.persistent:
            return self.run.copy()
        try:
            with private_open(self.path, os.O_RDONLY) as stream:
                fcntl.flock(stream, fcntl.LOCK_SH)
                return self.rows(stream)
        except FileNotFoundError:
            return []

    def start(self, identifier, resume):
        self.last = None
        self.baseline = Decimal(0)
        if resume:
            latest = next((r for r in reversed(self.history()) if r.get("session") == identifier), {})
            self.baseline = number(latest.get("session_total"))

    def record(self, identifier, total, usage, event_id=None):
        total = number(total)
        current = (total - self.baseline
                   if total is not None and self.baseline is not None and total >= self.baseline
                   else None)
        row = {
            "id": event_id or str(uuid.uuid4()),
            "session": identifier,
            "time": datetime.now(timezone.utc).isoformat(),
            "cost": str(current) if current is not None else None,
            "session_total": str(total) if total is not None else None,
            "usage": token_counts(usage),
        }
        if self.persistent:
            flags = os.O_RDWR | os.O_CREAT | os.O_APPEND
            with private_open(self.path, flags, "a+") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                stream.seek(0)
                if any(item["id"] == row["id"] for item in self.rows(stream)):
                    return
                stream.seek(0, os.SEEK_END)
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
        elif any(item["id"] == row["id"] for item in self.run):
            return
        self.baseline = total
        self.last = row
        self.run.append(row)

    def summary(self, history=None, *, row=None):
        history = self.history() if history is None else history
        row = self.last if row is None else row
        costs = f"Run: {total_cost(self.run)} | Local total: {total_cost(history)}"
        if row is None:
            return "No recorded turn.\n" + costs
        counts = token_counts(row.get("usage"))
        tokens = " | ".join(
            f"{label}: {counts[key]:,}" if key in counts else f"{label}: not reported"
            for label, key in TOKENS.items()
        )
        turn, session = number(row.get("cost")), number(row.get("session_total"))
        lines = [tokens, f"Turn: {money(turn)} | Session: {money(session)} | {costs}"]
        if session is None:
            lines.append("No session cost estimate was recorded for this turn.")
        elif turn is None:
            lines.append("Insufficient cost history to calculate this turn's estimate.")
        return "\n".join(lines)

    def overview(self, titles, *, today=None, width=80, active_session=None):
        rows = self.history()
        lines = activity_calendar(rows, today or datetime.now(timezone.utc).date(), width)
        if self.persistent:
            lines.append(f"Lifetime tokens: {token_label(rows)}")
        else:
            lines.extend(["Lifetime tokens: unavailable (usage persistence is off)",
                          f"This run tokens: {token_label(rows)}"])

        lines.extend(["", "Sessions · recorded tokens", "Tokens  |  Title  |  Session ID"])
        sessions = defaultdict(list)
        for row in rows:
            identifier = row.get("session")
            if isinstance(identifier, str) and identifier:
                sessions[identifier].append(row)
        for identifier in dict.fromkeys((*titles, *sessions)):
            amount = token_label(sessions[identifier]) if identifier in sessions else "not recorded"
            title = titles.get(identifier, "Transcript unavailable")
            if len(title) > 48:
                title = title[:47] + "…"
            lines.append(f"{amount}  |  {title}  |  {identifier}")
        if not titles and not sessions:
            lines.append("No recorded sessions.")
        turns = rows if active_session is None else sessions.get(active_session, [])
        scope = "current session" if active_session else "local history" if self.persistent else "this run"
        if turns:
            lines.extend(["", f"Last recorded turn · {scope}", self.summary(rows, row=turns[-1])])
        else:
            lines.extend(["", f"No recorded turn in {scope}.",
                          f"Run: {total_cost(self.run)} | Local total: {total_cost(rows)}"])
        return "\n".join(lines)
