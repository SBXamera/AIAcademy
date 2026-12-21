import json
import logging
import multiprocessing
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from factory.queue import claim_next, release_stale

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_task(qdir, tid, offset_s=0, depends_on=(), status="ready", fname=None, created_at=None):
    data = {
        "id": tid,
        "created_at": created_at or (BASE + timedelta(seconds=offset_s)).isoformat(),
        "depends_on": list(depends_on),
        "status": status,
    }
    (Path(qdir) / f"{fname or tid}.json").write_text(json.dumps(data))


def make_claim(qdir, tid, claimed_at):
    (Path(qdir) / f"{tid}.claim").write_text(
        json.dumps({"worker": "w", "claimed_at": claimed_at.isoformat()})
    )


def names(qdir, suffix):
    return sorted(p.name for p in Path(qdir).iterdir() if p.name.endswith(suffix))


def _slow_drain(qdir, wid):
    # Widen the window between creating a claim and its JSON content landing,
    # so a non-atomic claim is reliably visible to the releaser.
    real_dump = json.dump

    def slow_dump(*a, **k):
        time.sleep(0.05)
        return real_dump(*a, **k)

    json.dump = slow_dump
    while claim_next(Path(qdir), wid) is not None:
        pass


def _releaser(qdir, started, stop, out):
    returned = []
    passes = 0
    while not stop.is_set():
        returned += release_stale(Path(qdir), max_age_s=3600)
        passes += 1
        started.set()
    returned += release_stale(Path(qdir), max_age_s=3600)
    out.put((returned, passes))


def test_ac1_release_stale_never_deletes_live_claims(tmp_path):
    for i in range(50):
        make_task(tmp_path, f"T-{i:02d}", i)
    ctx = multiprocessing.get_context()
    started = ctx.Event()
    stop = ctx.Event()
    out = ctx.Queue()
    rel = ctx.Process(target=_releaser, args=(str(tmp_path), started, stop, out))
    rel.start()
    assert started.wait(60), "releaser never ran"
    workers = [ctx.Process(target=_slow_drain, args=(str(tmp_path), f"w{i}")) for i in range(5)]
    for p in workers:
        p.start()
    for p in workers:
        p.join(120)
    stop.set()
    rel.join(15)
    assert all(p.exitcode == 0 for p in workers)
    assert rel.exitcode == 0, "releaser crashed or hung"
    returned, passes = out.get(timeout=15)
    # the releaser looped while workers were claiming (each claim takes >= 50 ms)
    assert passes >= 5
    assert returned == []
    assert len(names(tmp_path, ".claim")) == 50


def test_ac2_claim_file_content(tmp_path):
    make_task(tmp_path, "T-1")
    before = datetime.now(timezone.utc)
    claim_next(tmp_path, "w-7")
    after = datetime.now(timezone.utc)
    data = json.loads((tmp_path / "T-1.claim").read_text())
    assert data["worker"] == "w-7"
    ts = datetime.fromisoformat(data["claimed_at"])
    assert ts.utcoffset() is not None
    assert before - timedelta(seconds=5) <= ts <= after + timedelta(seconds=5)


def test_ac3_temp_write_error_raised_and_cleaned(tmp_path, monkeypatch):
    make_task(tmp_path, "T-1")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("factory.queue.json.dump", boom)
    with pytest.raises(OSError, match="disk full"):
        claim_next(tmp_path, "w")
    assert names(tmp_path, ".claim") == []
    assert names(tmp_path, ".claimtmp") == []


def test_ac4_leftover_temp_files_ignored(tmp_path):
    make_task(tmp_path, "T-1")
    leftover = tmp_path / ".T-0.abc.claimtmp"
    leftover.write_text("")
    stale = tmp_path / ".T-1.xyz.claimtmp"
    stale.write_text("garbage")
    assert release_stale(tmp_path, max_age_s=0) == []
    assert claim_next(tmp_path, "w").id == "T-1"
    assert release_stale(tmp_path, max_age_s=0, now=BASE + timedelta(days=9999)) == ["T-1"]
    assert leftover.exists() and stale.exists()


def test_ac5_unreadable_claim_kept_with_warning(tmp_path, monkeypatch, caplog):
    make_claim(tmp_path, "T-1", BASE - timedelta(days=1))
    real = Path.read_text

    def fake(self, *a, **k):
        if self.name == "T-1.claim":
            raise PermissionError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", fake)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, now=BASE) == []
    assert (tmp_path / "T-1.claim").exists()
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "T-1.claim" in warnings[0].getMessage()


def test_ac6_id_tiebreak_alone(tmp_path):
    make_task(tmp_path, "T-a-", 0)
    make_task(tmp_path, "T-a", 0)
    assert claim_next(tmp_path, "w").id == "T-a"


def test_ac7_id_mismatch_skipped(tmp_path, caplog):
    make_task(tmp_path, "T-2", fname="T-1")
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert claim_next(tmp_path, "w") is None
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "T-1.json" in warnings[0].getMessage()
    assert names(tmp_path, ".claim") == []


def test_ac8_naive_created_at_skipped(tmp_path, caplog):
    make_task(tmp_path, "T-1", created_at="2026-12-21T10:00:00")
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert claim_next(tmp_path, "w") is None
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "T-1.json" in warnings[0].getMessage()
    assert names(tmp_path, ".claim") == []


def test_ac9_reference_to_req001_tests():
    """AC-9 is proven by the verify command running tests/test_queue_claim.py
    unchanged; this only checks that file is still present."""
    assert Path(__file__).with_name("test_queue_claim.py").exists()


def test_ac10_lost_race_returns_none_and_cleans(tmp_path, monkeypatch):
    make_task(tmp_path, "T-1")

    def lost(*a, **k):
        raise FileExistsError("exists")

    monkeypatch.setattr("factory.queue.os.link", lost)
    assert claim_next(tmp_path, "w") is None
    assert names(tmp_path, ".claimtmp") == []


def test_ac11_link_error_raised_and_cleaned(tmp_path, monkeypatch):
    make_task(tmp_path, "T-1")

    def denied(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr("factory.queue.os.link", denied)
    with pytest.raises(PermissionError):
        claim_next(tmp_path, "w")
    assert names(tmp_path, ".claim") == []
    assert names(tmp_path, ".claimtmp") == []


def test_ac12_threads_get_distinct_tasks(tmp_path):
    for i in range(20):
        make_task(tmp_path, f"T-{i:02d}", i)
    barrier = threading.Barrier(20)
    results = []
    lock = threading.Lock()

    def run(i):
        barrier.wait()
        t = claim_next(tmp_path, f"w{i}")
        with lock:
            results.append(t.id if t else None)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert None not in results
    assert len(set(results)) == 20
    assert len(names(tmp_path, ".claim")) == 20
    assert names(tmp_path, ".claimtmp") == []


def test_ac13_dependency_with_mismatched_id_not_done(tmp_path):
    make_task(tmp_path, "T-9", 0, status="done", fname="T-1")
    make_task(tmp_path, "T-2", 1, depends_on=["T-1"])
    assert claim_next(tmp_path, "w") is None


def test_ac13_unusable_dependency_not_done(tmp_path):
    make_task(tmp_path, "T-1", 0, status="done", created_at="2026-12-21T10:00:00")
    make_task(tmp_path, "T-2", 1, depends_on=["T-1"])
    assert claim_next(tmp_path, "w") is None
    assert names(tmp_path, ".claim") == []


def test_ac14_claim_vanishing_during_read_is_silent(tmp_path, monkeypatch, caplog):
    make_claim(tmp_path, "T-1", BASE - timedelta(days=1))

    def gone(self, *a, **k):
        raise FileNotFoundError("gone")

    monkeypatch.setattr(Path, "read_text", gone)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, now=BASE) == []
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_ac15_failed_delete_keeps_claim_with_warning(tmp_path, monkeypatch, caplog):
    make_claim(tmp_path, "T-1", BASE - timedelta(days=1))

    def denied(self, *a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "unlink", denied)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, now=BASE) == []
    assert (tmp_path / "T-1.claim").exists()
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "T-1.claim" in warnings[0].getMessage()
