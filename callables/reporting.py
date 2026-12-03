"""Progress and alerts from inside a run: a status message and bars people watch on the run's page while it works,
and alerts that notify the people who run it.

On the platform each update is one marker line on stdout, which the platform reads like the result line. Locally
(`call local`, tests, plain `python`) it's a line of text on stderr instead, so the code runs the same way anywhere.
Any language can report progress the same way: print a marker line (see the guide).

    from callables import progress

    progress("Fetching invoices", done=120, total=400, unit="invoices")

    with progress.bar("Downloading", total=len(urls)) as bar:
        for url in urls:
            ...
            bar.advance()

Bad input never breaks a run: long text is cut and unusable numbers are dropped.
"""
import json
import os
import sys
import threading
import time
import uuid
from typing import Any, Iterable, Iterator, TypeVar

T = TypeVar("T")

PROGRESS_MARKER = "__CALLABLES_PROGRESS__"
ALERT_MARKER = "__CALLABLES_ALERT__"
ALERT_LEVELS = ("info", "warning", "error")
MAX_DETAIL = 2000
MAX_KEY = 100
MAX_TEXT = 200
MAX_UNIT = 30
# One bar sends at most this often; the platform shows the latest state, so the skipped updates aren't missed
MIN_INTERVAL = 0.25
MAIN_ID = "main"

_write_lock = threading.Lock()


def on_platform() -> bool:
    return bool(os.environ.get("CALLABLES_RUN_ID"))


def _clip(text: Any, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(text if text is not None else "").split())  # one line, so it can't break the marker line
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _count(value: Any) -> int | None:
    """A whole, non-negative number, or None for anything else (a bad value is dropped, not raised)."""
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number >= 0 else None


def _parent_id(parent: Any) -> str | None:
    if parent is None:
        return None
    return parent.id if hasattr(parent, "id") else _clip(parent, 100)


def emit(marker: str, payload: dict[str, Any], local_text: str | None) -> None:
    """One whole line in one write, under a lock: print() writes the text and the newline separately, so two threads
    could interleave them. Locally, the readable text goes to stderr, keeping stdout for the function's own output."""
    if on_platform():
        line = marker + json.dumps({k: v for k, v in payload.items() if v is not None}, default=str) + "\n"
        with _write_lock:
            sys.stdout.flush()  # the function's own prints first, so the log keeps its order
            sys.stdout.write(line)
            sys.stdout.flush()
    elif local_text:
        with _write_lock:
            sys.stderr.write(local_text + "\n")
            sys.stderr.flush()


class Bar:
    """One progress bar. Use it from as many threads as you like: `advance()` is safe to share.

    Without a total it shows activity and a running count ("120 so far"); with one it fills up and the platform
    estimates the time left.
    """

    kind = "bar"

    def __init__(self, text: str = "", total: int | None = None, unit: str | None = None, parent: Any = None,
                 id: str | None = None, done: int | None = None):  # noqa: A002
        self.id = id or uuid.uuid4().hex[:12]
        self.text = _clip(text)
        self.total = _count(total)
        self.unit = (_clip(unit, MAX_UNIT) or None) if unit is not None else None
        self.parent = _parent_id(parent)
        self.done: int | None = _count(done) if _count(done) is not None else (0 if self.total is not None else None)
        self.state = "running"
        self._lock = threading.Lock()
        self._sent = 0.0
        self._dirty = False
        with self._lock:
            self._send(force=True)

    def update(self, done: int | None = None, text: str | None = None, total: int | None = None,
               unit: str | None = None) -> "Bar":
        """Set the count, message, total or unit. Only what you pass changes."""
        with self._lock:
            force = False
            if text is not None and _clip(text) != self.text:
                self.text, force = _clip(text), True
            if total is not None and _count(total) is not None:
                force = force or _count(total) != self.total
                self.total = _count(total)
            if unit is not None:
                self.unit = _clip(unit, MAX_UNIT) or None
            if done is not None and _count(done) is not None:
                self.done = _count(done)
            self._send(force=force or self._finished())
        return self

    def advance(self, n: int = 1) -> "Bar":
        """Add n to the count."""
        with self._lock:
            step = _count(n)
            if step is not None:
                self.done = (self.done or 0) + step
            self._send(force=self._finished())
        return self

    def close(self) -> None:
        """Done with this bar: it leaves the live view and stays in the run's history."""
        with self._lock:
            if self.state != "running":
                return
            self.state = "closed"
            self._send(force=True)

    def __enter__(self) -> "Bar":
        return self

    def __exit__(self, *exc: Any) -> bool:
        self.close()
        return False

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.text!r}, done={self.done}, total={self.total})"

    def flush(self) -> None:
        """Send an update that was held back by the rate limit."""
        with self._lock:
            if self._dirty:
                self._send(force=True)

    def _finished(self) -> bool:
        return self.total is not None and self.done is not None and self.done >= self.total

    def payload(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "text": self.text, "done": self.done, "total": self.total,
                "unit": self.unit, "parent": self.parent, "state": self.state}

    def local_text(self) -> str:
        count = ""
        if self.done is not None:
            count = f"{self.done}/{self.total}" if self.total is not None else f"{self.done}"
            count = f" ({count}{' ' + self.unit if self.unit else ''})"
        return f"[progress] {self.text or 'Working'}{count}{' · closed' if self.state == 'closed' else ''}"

    def _send(self, force: bool = False) -> None:
        """Call with self._lock held."""
        now = time.monotonic()
        if not force and now - self._sent < MIN_INTERVAL:
            self._dirty = True
            _pending.add(self)
            return
        self._sent, self._dirty = now, False
        _pending.discard(self)
        emit(PROGRESS_MARKER, self.payload(), self.local_text())


class Step:
    """A named stage of the run, shown as a checklist item: running while the `with` block runs, then done, or failed
    if the block raises (the exception carries on as usual). The platform times each step."""

    kind = "step"

    def __init__(self, name: str, id: str | None = None, parent: Any = None):  # noqa: A002
        self.name = _clip(name) or "Step"
        # Matched against the declared steps by name; pass id when the label shown differs from the declared name
        self.id = "step:" + (_clip(id, 100) if id else self.name)
        self.parent = _parent_id(parent)
        self.state = "waiting"
        self._started: float | None = None

    def __enter__(self) -> "Step":
        self.state, self._started = "running", time.monotonic()
        self._send()
        return self

    def __exit__(self, exc_type: Any, *exc: Any) -> bool:
        self.state = "failed" if exc_type is not None else "done"
        self._send()
        return False

    def __repr__(self) -> str:
        return f"Step({self.name!r}, state={self.state!r})"

    def payload(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "text": self.name, "parent": self.parent, "state": self.state}

    def local_text(self) -> str:
        if self.state == "running":
            return f"[step] {self.name}…"
        took = f" ({time.monotonic() - self._started:.1f}s)" if self._started is not None else ""
        return f"[step] {'✓' if self.state == 'done' else '✗'} {self.name}{' failed' if self.state == 'failed' else ''}{took}"

    def _send(self) -> None:
        emit(PROGRESS_MARKER, self.payload(), self.local_text())


# Bars with an update the rate limit held back; sent before the result so the final numbers always arrive
_pending: set[Bar] = set()
_main: Bar | None = None
_main_lock = threading.Lock()


def flush() -> None:
    """Send every held-back update. The runtime calls this before it reports the result."""
    for bar in list(_pending):
        bar.flush()


class Progress:
    """`progress(...)` updates the run's main status; `progress.bar(...)` makes more bars, one per task;
    `progress.step(...)` marks named stages."""

    def __call__(self, text: str | None = None, done: int | None = None, total: int | None = None,
                 unit: str | None = None) -> Bar:
        """Update the run's main status line: a message, and a bar when you pass counts.

            progress("Fetching invoices")
            progress("Fetching invoices", done=120, total=400, unit="invoices")
        """
        global _main
        with _main_lock:
            if _main is None or _main.state != "running":
                _main = Bar(text or "", total=total, unit=unit, id=MAIN_ID, done=done)
                return _main
        return _main.update(done=done, text=text, total=total, unit=unit)

    def bar(self, text: str = "", total: int | None = None, unit: str | None = None, parent: Any = None) -> Bar:
        """A separate bar, for work running alongside other work (threads, async tasks, worker processes).

        `parent` nests it under another bar or step on the run's page.
        """
        return Bar(text, total=total, unit=unit, parent=parent)

    def step(self, name: str, id: str | None = None, parent: Any = None) -> Step:  # noqa: A002
        """A named stage, as a checklist item on the run's page. Several can run at once.

            with progress.step("Render PDF"):
                ...
        """
        return Step(name, id=id, parent=parent)

    def plan(self, steps: list[str]) -> None:
        """The steps this run will go through, in order, shown as a checklist with every item waiting. Replaces the
        steps declared in @deploy(steps=...), for when the stages depend on the inputs."""
        names = list(dict.fromkeys(_clip(s) for s in steps or [] if _clip(s)))
        emit(PROGRESS_MARKER, {"kind": "plan", "steps": names}, f"[plan] {' → '.join(names)}" if names else None)

    def skip(self, name: str, reason: str | None = None, id: str | None = None) -> None:  # noqa: A002
        """Mark a planned step skipped, with a reason people see. Steps that never ran are marked for you when the run
        ends: skipped if it succeeded, not reached if it failed."""
        step = Step(name, id=id)
        payload = {**step.payload(), "state": "skipped", "reason": _clip(reason) if reason else None}
        emit(PROGRESS_MARKER, payload, f"[step] – {step.name} skipped{': ' + _clip(reason) if reason else ''}")

    def iter(self, iterable: Iterable[T], text: str = "", total: int | None = None, unit: str | None = None,
             parent: Any = None) -> Iterator[T]:  # noqa: A003
        """Loop with a bar: yields each item and counts it once the loop body is done with it. The total comes from
        len() when the iterable has one. Each loop gets its own bar, so parallel loops don't collide.

            for invoice in progress.iter(invoices, "Sending invoices", unit="invoices"):
                send(invoice)
        """
        if total is None:
            try:
                total = len(iterable)  # type: ignore[arg-type]
            except TypeError:
                total = None
        with Bar(text, total=total, unit=unit, parent=parent) as bar:
            for item in iterable:
                yield item
                bar.advance()


progress = Progress()


def alert(title: str, detail: str | None = None, level: str = "info", key: str | None = None) -> None:
    """Notify the people who run this callable: the person who started the run, or for a scheduled run the person
    it runs as. It arrives on their phone and in the web app while the run is still going, and shows on the run's
    page. Your code says what happened; people choose how they hear about it.

        alert("Stripe balance below $100", level="warning", key="low-balance")

    Args:
        title: The headline, shown on a phone's lock screen. Up to 200 characters.
        detail: Longer text, shown when the alert is opened. Up to 2,000 characters.
        level: "info", "warning" or "error".
        key: Alerts with the same key from the same callable are sent at most once an hour; repeats only add to a
            count ("×12"). Use it for alerts a frequent schedule would otherwise send every run.
    """
    if level not in ALERT_LEVELS:
        level = "info"
    title = _clip(title) or "Alert"
    detail = str(detail).strip()[:MAX_DETAIL] if detail else None
    payload = {"title": title, "detail": detail, "level": level, "key": _clip(key, MAX_KEY) if key else None}
    local = f"[alert {level}] {title}" + (f"\n  {detail}" if detail else "")
    emit(ALERT_MARKER, payload, local)
