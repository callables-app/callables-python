import json
import threading

import pytest

from callables import progress, reporting
from callables.reporting import PROGRESS_MARKER


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(reporting, "_main", None)
    reporting._pending.clear()
    yield
    reporting._pending.clear()


@pytest.fixture
def platform(monkeypatch):
    monkeypatch.setenv("CALLABLES_RUN_ID", "run-1")
    monkeypatch.setattr(reporting, "MIN_INTERVAL", 0)


def markers(out: str, marker: str = PROGRESS_MARKER) -> list[dict]:
    lines = out.splitlines()
    assert all(line.startswith(marker) for line in lines), lines
    return [json.loads(line.removeprefix(marker)) for line in lines]


def test_locally_progress_is_readable_text_on_stderr(capsys, monkeypatch):
    monkeypatch.delenv("CALLABLES_RUN_ID", raising=False)
    progress("Fetching invoices", done=120, total=400, unit="invoices")
    out = capsys.readouterr()
    assert out.out == ""
    assert "[progress] Fetching invoices (120/400 invoices)" in out.err


def test_on_the_platform_progress_is_a_marker_line(capsys, platform):
    progress("Fetching invoices")
    progress(done=3, total=10)
    first, second = markers(capsys.readouterr().out)
    assert first == {"id": "main", "kind": "bar", "text": "Fetching invoices", "state": "running"}
    assert second == {"id": "main", "kind": "bar", "text": "Fetching invoices", "done": 3, "total": 10,
                      "state": "running"}


def test_bad_input_is_cut_or_dropped_never_raised(capsys, platform):
    progress("x" * 500 + "\nsecond line", done="lots", total=-4, unit="u" * 80)
    (sent,) = markers(capsys.readouterr().out)
    assert len(sent["text"]) == reporting.MAX_TEXT and "\n" not in sent["text"]
    assert "done" not in sent and "total" not in sent
    assert len(sent["unit"]) == reporting.MAX_UNIT


def test_bars_have_their_own_ids_and_nest(capsys, platform):
    with progress.bar("Downloading", total=2) as a:
        b = progress.bar("Transcribing", parent=a)
        a.advance()
        b.update(5, text="Transcribing clip 5")
    sent = markers(capsys.readouterr().out)
    assert len({s["id"] for s in sent}) == 2
    assert sent[1]["parent"] == a.id
    assert sent[-1] == {"id": a.id, "kind": "bar", "text": "Downloading", "done": 1, "total": 2, "state": "closed"}


def test_rapid_updates_are_held_back_then_flushed(capsys, monkeypatch):
    monkeypatch.setenv("CALLABLES_RUN_ID", "run-1")
    bar = progress.bar("Counting", total=1000)
    for _ in range(500):
        bar.advance()
    sent = markers(capsys.readouterr().out)
    assert len(sent) < 5  # not one line per advance
    reporting.flush()
    assert markers(capsys.readouterr().out)[-1]["done"] == 500


def test_reaching_the_total_is_always_sent(capsys, monkeypatch):
    monkeypatch.setenv("CALLABLES_RUN_ID", "run-1")
    bar = progress.bar("Counting", total=3)
    bar.advance(3)
    assert markers(capsys.readouterr().out)[-1]["done"] == 3


def test_threads_sharing_a_bar_never_garble_lines(capsys, platform):
    bar = progress.bar("Work", total=800)

    def worker():
        for _ in range(100):
            bar.advance()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    sent = markers(capsys.readouterr().out)  # every line parses
    assert sent[-1]["done"] == 800


def test_iter_counts_items_and_takes_the_total_from_len(capsys, platform):
    seen = [x for x in progress.iter(["a", "b", "c"], "Letters", unit="letters")]
    assert seen == ["a", "b", "c"]
    sent = markers(capsys.readouterr().out)
    assert sent[0]["total"] == 3 and sent[0]["done"] == 0
    assert [s["done"] for s in sent[1:]] == [1, 2, 3, 3]
    assert sent[-1]["state"] == "closed"


def test_iter_without_a_length_counts_up(capsys, platform):
    list(progress.iter((x for x in range(2)), "Generated"))
    sent = markers(capsys.readouterr().out)
    assert "total" not in sent[0]
    assert sent[-1]["done"] == 2


def test_iter_closes_its_bar_when_the_loop_breaks_early(capsys, platform):
    for x in progress.iter(range(10), "Searching"):
        if x == 2:
            break
    import gc
    gc.collect()
    sent = markers(capsys.readouterr().out)
    assert sent[-1]["state"] == "closed" and sent[-1]["done"] == 2


def test_a_step_runs_then_is_done(capsys, platform):
    with progress.step("Render PDF") as step:
        progress.bar("Pages", total=2, parent=step).close()
    sent = markers(capsys.readouterr().out)
    assert sent[0] == {"id": "step:Render PDF", "kind": "step", "text": "Render PDF", "state": "running"}
    assert sent[1]["parent"] == "step:Render PDF"
    assert sent[-1]["state"] == "done"


def test_a_step_that_raises_is_failed_and_the_error_carries_on(capsys, platform):
    with pytest.raises(RuntimeError):
        with progress.step("Upload", id="Upload files"):
            raise RuntimeError("no network")
    sent = markers(capsys.readouterr().out)
    assert sent[-1] == {"id": "step:Upload files", "kind": "step", "text": "Upload", "state": "failed"}


def test_locally_steps_print_a_checklist(capsys, monkeypatch):
    monkeypatch.delenv("CALLABLES_RUN_ID", raising=False)
    with progress.step("Download"):
        pass
    err = capsys.readouterr().err
    assert "[step] Download…" in err and "[step] ✓ Download (" in err


def test_plan_lists_the_steps_once_each(capsys, platform):
    progress.plan(["Download", "Render", "Download", ""])
    assert markers(capsys.readouterr().out) == [{"kind": "plan", "steps": ["Download", "Render"]}]


def test_skip_marks_a_step_with_a_reason(capsys, platform):
    progress.skip("Email report", reason="no recipients")
    assert markers(capsys.readouterr().out) == [{"id": "step:Email report", "kind": "step", "text": "Email report",
                                                 "state": "skipped", "reason": "no recipients"}]


def test_alert_is_a_marker_line_on_the_platform(capsys, platform):
    from callables import alert
    from callables.reporting import ALERT_MARKER

    alert("Stripe balance low", detail="Balance is $42", level="warning", key="low-balance")
    alert("Odd level", level="panic")
    first, second = markers(capsys.readouterr().out, ALERT_MARKER)
    assert first == {"title": "Stripe balance low", "detail": "Balance is $42", "level": "warning",
                     "key": "low-balance"}
    assert second == {"title": "Odd level", "level": "info"}


def test_alert_prints_locally(capsys, monkeypatch):
    from callables import alert

    monkeypatch.delenv("CALLABLES_RUN_ID", raising=False)
    alert("Sync failed", detail="3 accounts", level="error")
    assert "[alert error] Sync failed\n  3 accounts" in capsys.readouterr().err
