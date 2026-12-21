import json
import logging
import multiprocessing
import os
import stat
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from factory.queue import claim_next, release_stale

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
STALE = NOW - timedelta(hours=2)


def make_task(qdir, tid):
    (Path(qdir) / f"{tid}.json").write_text(
        json.dumps(
            {"id": tid, "created_at": NOW.isoformat(), "depends_on": [], "status": "ready"}
        )
    )


def make_claim(qdir, tid, claimed_at=STALE):
    (Path(qdir) / f"{tid}.claim").write_text(
        json.dumps({"worker": "w", "claimed_at": claimed_at.isoformat()})
    )


def write_lock(qdir, content):
    (Path(qdir) / ".release.lock").write_text(
        content if isinstance(content, str) else json.dumps(content)
    )


def lock_json(age_s):
    return {"pid": 1, "locked_at": (NOW - timedelta(seconds=age_s)).isoformat()}


def names(qdir, suffix):
    return sorted(p.name for p in Path(qdir).iterdir() if p.name.endswith(suffix))


def no_lock_or_tmp(qdir):
    return not (Path(qdir) / ".release.lock").exists() and names(qdir, ".claimtmp") == []


# ---- AC-1 ----

def test_ac1_stale_claim_not_deleted_after_reclaim(tmp_path, monkeypatch):
    make_task(tmp_path, "T-1")
    make_claim(tmp_path, "T-1")
    paused = threading.Event()
    resume = threading.Event()
    result = {}
    real_read = Path.read_text

    def fake_read(self, *a, **k):
        text = real_read(self, *a, **k)
        if self.name == "T-1.claim" and threading.current_thread().name == "releaser-A":
            paused.set()
            assert resume.wait(timeout=30)
        return text

    monkeypatch.setattr(Path, "read_text", fake_read)

    def run_a():
        result["A"] = release_stale(tmp_path, now=NOW)

    a = threading.Thread(target=run_a, name="releaser-A")
    a.start()
    assert paused.wait(timeout=30)
    try:
        assert release_stale(tmp_path, now=NOW) == []  # B
        assert (tmp_path / "T-1.claim").exists()
    finally:
        resume.set()
        a.join(timeout=30)
    assert result["A"] == ["T-1"]
    assert not (tmp_path / "T-1.claim").exists()
    task = claim_next(tmp_path, "w2")
    assert task is not None and task.id == "T-1"
    assert release_stale(tmp_path, now=NOW) == []  # C
    assert (tmp_path / "T-1.claim").exists()
    assert not (tmp_path / ".release.lock").exists()


# ---- AC-2 ----

def _proc_release(qdir, barrier, out):
    reads = []
    real_read = Path.read_text

    def counting(self, *a, **k):
        if self.name.endswith(".claim"):
            reads.append(self.name)
        return real_read(self, *a, **k)

    Path.read_text = counting
    barrier.wait()
    ids = release_stale(Path(qdir), now=NOW)
    out.put((ids, reads))


def test_ac2_four_processes_each_claim_released_once(tmp_path):
    ids = [f"T-{i}" for i in range(10)]
    for tid in ids:
        make_claim(tmp_path, tid)
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(4)
    out = ctx.Queue()
    procs = [ctx.Process(target=_proc_release, args=(str(tmp_path), barrier, out)) for _ in range(4)]
    for p in procs:
        p.start()
    results = [out.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    assert [p.exitcode for p in procs] == [0, 0, 0, 0]
    returned = sorted(i for r, _ in results for i in r)
    assert returned == sorted(ids)
    # Serialized releasers: every claim is read by exactly one process.
    assert sorted(n for _, reads in results for n in reads) == sorted(f"{i}.claim" for i in ids)
    assert names(tmp_path, ".claim") == []


# ---- AC-3 ----

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_ac3_claim_file_readable_by_others(tmp_path):
    make_task(tmp_path, "T-1")
    assert claim_next(tmp_path, "w") is not None
    mode = stat.S_IMODE(os.stat(tmp_path / "T-1.claim").st_mode)
    assert mode & 0o044 == 0o044


# ---- AC-4 ----

def test_ac4_fresh_lock_blocks_release(tmp_path):
    make_claim(tmp_path, "T-1")
    write_lock(tmp_path, lock_json(10))
    before = (tmp_path / "T-1.claim").read_bytes()
    assert release_stale(tmp_path, now=NOW) == []
    assert (tmp_path / "T-1.claim").read_bytes() == before
    assert (tmp_path / ".release.lock").exists()


# ---- AC-5 ----

@pytest.mark.parametrize(
    "content",
    [
        json.dumps(lock_json(301)),
        "",
        "not json{",
        json.dumps({"pid": 1, "locked_at": NOW.replace(tzinfo=None).isoformat()}),
    ],
    ids=["old", "empty", "invalid-json", "no-timezone"],
)
def test_ac5_old_or_unusable_lock_is_broken(tmp_path, caplog, content):
    make_claim(tmp_path, "T-1")
    write_lock(tmp_path, content)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, now=NOW) == ["T-1"]
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert ".release.lock" in warnings[0].getMessage()
    assert not (tmp_path / ".release.lock").exists()


@pytest.mark.parametrize("age_s", [300, -60], ids=["exactly-300", "future"])
def test_ac5_boundary_and_future_lock_is_fresh(tmp_path, age_s):
    make_claim(tmp_path, "T-1")
    write_lock(tmp_path, lock_json(age_s))
    assert release_stale(tmp_path, now=NOW) == []
    assert (tmp_path / "T-1.claim").exists()


# ---- AC-6 ----

def test_ac6_lock_and_tmp_removed_after_return(tmp_path):
    make_claim(tmp_path, "T-1")
    assert release_stale(tmp_path, now=NOW) == ["T-1"]
    assert no_lock_or_tmp(tmp_path)


def test_ac6_lock_and_tmp_removed_when_listing_raises(tmp_path, monkeypatch):
    make_claim(tmp_path, "T-1")
    real_glob = Path.glob

    def boom(self, pattern, *a, **k):
        if pattern == "*.claim":
            raise RuntimeError("listing failed")
        return real_glob(self, pattern, *a, **k)

    monkeypatch.setattr(Path, "glob", boom)
    with pytest.raises(RuntimeError, match="listing failed"):
        release_stale(tmp_path, now=NOW)
    assert no_lock_or_tmp(tmp_path)
    assert (tmp_path / "T-1.claim").exists()


# ---- AC-7 ----

def test_ac7_claim_next_ignores_release_lock(tmp_path):
    make_task(tmp_path, "T-1")
    write_lock(tmp_path, {"pid": 1, "locked_at": datetime.now(timezone.utc).isoformat()})
    task = claim_next(tmp_path, "w")
    assert task is not None and task.id == "T-1"
    assert (tmp_path / ".release.lock").exists()


# ---- AC-9 ----

def test_ac9_retry_link_loses_race(tmp_path, monkeypatch):
    make_claim(tmp_path, "T-1")
    write_lock(tmp_path, lock_json(301))

    def exists(*a, **k):
        raise FileExistsError("lock taken")

    monkeypatch.setattr("factory.queue.os.link", exists)
    assert release_stale(tmp_path, now=NOW) == []
    assert (tmp_path / "T-1.claim").exists()
    assert names(tmp_path, ".claimtmp") == []


# ---- AC-10 ----

def test_ac10_lock_delete_failure_is_warned_not_raised(tmp_path, monkeypatch, caplog):
    make_claim(tmp_path, "T-1")
    real_unlink = os.unlink

    def fake_unlink(path, *a, **k):
        if str(path).endswith(".release.lock"):
            raise PermissionError("denied")
        return real_unlink(path, *a, **k)

    monkeypatch.setattr("factory.queue.os.unlink", fake_unlink)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, now=NOW) == ["T-1"]
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert ".release.lock" in warnings[0].getMessage()
    assert names(tmp_path, ".claimtmp") == []


# ---- AC-11 ----

def test_ac11_naive_now_raises_and_leaves_nothing(tmp_path):
    make_claim(tmp_path, "T-1")
    with pytest.raises(ValueError):
        release_stale(tmp_path, now=datetime(2026, 1, 1))
    assert no_lock_or_tmp(tmp_path)
    assert (tmp_path / "T-1.claim").exists()


# ---- AC-12 ----

def test_ac12_chmod_failure_raised_and_cleaned(tmp_path, monkeypatch):
    make_task(tmp_path, "T-1")

    def denied(*a, **k):
        raise PermissionError("chmod denied")

    monkeypatch.setattr("factory.queue.os.chmod", denied)
    with pytest.raises(PermissionError):
        claim_next(tmp_path, "w")
    assert names(tmp_path, ".claim") == []
    assert names(tmp_path, ".claimtmp") == []
