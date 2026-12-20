import json
import logging
import multiprocessing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from factory.queue import Task, claim_next, release_stale

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_task(qdir, tid, offset_s=0, depends_on=(), status="ready"):
    data = {
        "id": tid,
        "created_at": (BASE + timedelta(seconds=offset_s)).isoformat(),
        "depends_on": list(depends_on),
        "status": status,
    }
    (Path(qdir) / f"{tid}.json").write_text(json.dumps(data))


def make_claim(qdir, tid, claimed_at):
    (Path(qdir) / f"{tid}.claim").write_text(
        json.dumps({"worker": "w", "claimed_at": claimed_at.isoformat()})
    )


def listing(qdir):
    return sorted(p.name for p in Path(qdir).iterdir())


def _worker(qdir, wid, barrier, out):
    barrier.wait()
    t = claim_next(Path(qdir), wid)
    out.put(t.id if t else None)


def _run_workers(qdir, n):
    ctx = multiprocessing.get_context()
    barrier = ctx.Barrier(n)
    out = ctx.Queue()
    procs = [ctx.Process(target=_worker, args=(str(qdir), f"w{i}", barrier, out)) for i in range(n)]
    for p in procs:
        p.start()
    results = [out.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(60)
    return results


def test_ac1_oldest_ready_task_claimed(tmp_path):
    make_task(tmp_path, "T-1", 20)
    make_task(tmp_path, "T-2", 0)
    make_task(tmp_path, "T-3", 10)
    t = claim_next(tmp_path, "w")
    assert isinstance(t, Task)
    assert t.id == "T-2"
    assert t.created_at == BASE
    assert (tmp_path / "T-2.claim").exists()
    assert not (tmp_path / "T-3.claim").exists()


def test_ac2_concurrent_claims_one_winner(tmp_path):
    make_task(tmp_path, "T-1")
    results = _run_workers(tmp_path, 20)
    assert results.count("T-1") == 1
    assert results.count(None) == 19


def test_ac3_unfinished_dependency_not_claimed(tmp_path):
    make_task(tmp_path, "T-1", status="in-progress")
    make_task(tmp_path, "T-2", depends_on=["T-1"])
    assert claim_next(tmp_path, "w") is None
    assert not (tmp_path / "T-2.claim").exists()


def test_ac3_done_dependency_allows_claim(tmp_path):
    make_task(tmp_path, "T-1", status="done")
    make_task(tmp_path, "T-2", depends_on=["T-1"])
    assert claim_next(tmp_path, "w").id == "T-2"


def test_ac4_no_ready_tasks_creates_nothing(tmp_path):
    make_task(tmp_path, "T-1", status="done")
    before = listing(tmp_path)
    assert claim_next(tmp_path, "w") is None
    assert listing(tmp_path) == before


def test_ac4_already_claimed_not_ready(tmp_path):
    make_task(tmp_path, "T-1")
    make_claim(tmp_path, "T-1", BASE)
    assert claim_next(tmp_path, "w") is None


def test_ac5_release_only_old_claims(tmp_path):
    make_task(tmp_path, "T-old")
    make_task(tmp_path, "T-new")
    make_claim(tmp_path, "T-old", BASE)
    make_claim(tmp_path, "T-new", BASE + timedelta(seconds=3000))
    now = BASE + timedelta(seconds=4000)
    assert release_stale(tmp_path, 3600, now) == ["T-old"]
    assert not (tmp_path / "T-old.claim").exists()
    assert (tmp_path / "T-new.claim").exists()


def test_ac5_default_now_is_current_utc(tmp_path):
    make_task(tmp_path, "T-1")
    make_claim(tmp_path, "T-1", datetime.now(timezone.utc) - timedelta(days=1))
    assert release_stale(tmp_path) == ["T-1"]


def test_ac6_invalid_json_claim_is_stale(tmp_path, caplog):
    make_task(tmp_path, "T-1")
    (tmp_path / "T-1.claim").write_text("{not json")
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, 3600, BASE) == ["T-1"]
    assert not (tmp_path / "T-1.claim").exists()
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_ac7_five_workers_five_tasks(tmp_path):
    for i in range(5):
        make_task(tmp_path, f"T-{i}", i)
    results = _run_workers(tmp_path, 5)
    assert None not in results
    assert sorted(results) == [f"T-{i}" for i in range(5)]
    for i in range(5):
        assert (tmp_path / f"T-{i}.claim").exists()


def test_ac8_equal_created_at_ordered_by_id(tmp_path):
    make_task(tmp_path, "T-b", 0)
    make_task(tmp_path, "T-a", 0)
    assert claim_next(tmp_path, "w").id == "T-a"


def test_ac9_bad_task_files_skipped_with_warning(tmp_path, caplog):
    (tmp_path / "bad.json").write_text("{nope")
    (tmp_path / "partial.json").write_text(json.dumps({"id": "partial"}))
    make_task(tmp_path, "T-1")
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        t = claim_next(tmp_path, "w")
    assert t.id == "T-1"
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("bad.json" in m for m in msgs) == 1
    assert sum("partial.json" in m for m in msgs) == 1


def test_ac9_single_bad_file_one_warning(tmp_path, caplog):
    (tmp_path / "bad.json").write_text("{nope")
    make_task(tmp_path, "T-1")
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        claim_next(tmp_path, "w")
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_ac10_missing_dependency_not_claimed(tmp_path):
    make_task(tmp_path, "T-1", depends_on=["T-ghost"])
    assert claim_next(tmp_path, "w") is None


def test_ac10_blocked_task_not_claimed(tmp_path):
    make_task(tmp_path, "T-1", status="blocked")
    assert claim_next(tmp_path, "w") is None


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"worker": "w"}),
        json.dumps({"worker": "w", "claimed_at": "yesterday"}),
        json.dumps({"worker": "w", "claimed_at": "2026-01-01T00:00:00"}),
        json.dumps({"worker": "w", "claimed_at": 12345}),
        json.dumps([1, 2]),
    ],
)
def test_ac11_unusable_claimed_at_is_stale(tmp_path, caplog, content):
    make_task(tmp_path, "T-1")
    (tmp_path / "T-1.claim").write_text(content)
    with caplog.at_level(logging.WARNING, logger="factory.queue"):
        assert release_stale(tmp_path, 3600, BASE) == ["T-1"]
    assert not (tmp_path / "T-1.claim").exists()
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_ac12_boundary_is_strict(tmp_path):
    make_task(tmp_path, "T-60")
    make_task(tmp_path, "T-61")
    now = BASE + timedelta(seconds=1000)
    make_claim(tmp_path, "T-60", now - timedelta(seconds=60))
    make_claim(tmp_path, "T-61", now - timedelta(seconds=61))
    assert release_stale(tmp_path, 60, now) == ["T-61"]
    assert (tmp_path / "T-60.claim").exists()
    assert not (tmp_path / "T-61.claim").exists()


def test_ac13_done_task_claim_released_json_untouched(tmp_path):
    make_task(tmp_path, "T-1", status="done")
    make_task(tmp_path, "T-2")
    make_claim(tmp_path, "T-1", BASE)
    make_claim(tmp_path, "T-2", BASE)
    before = {p.name: p.read_bytes() for p in tmp_path.glob("*.json")}
    assert sorted(release_stale(tmp_path, 60, BASE + timedelta(seconds=999))) == ["T-1", "T-2"]
    assert not (tmp_path / "T-1.claim").exists()
    assert {p.name: p.read_bytes() for p in tmp_path.glob("*.json")} == before


def test_ac13_claim_next_does_not_modify_json(tmp_path):
    make_task(tmp_path, "T-1")
    before = (tmp_path / "T-1.json").read_bytes()
    claim_next(tmp_path, "w")
    assert (tmp_path / "T-1.json").read_bytes() == before


def test_ac14_missing_queue_dir(tmp_path):
    missing = tmp_path / "nope"
    assert claim_next(missing, "w") is None
    assert release_stale(missing) == []
    assert not missing.exists()


def test_ac15_empty_worker_id_raises(tmp_path):
    make_task(tmp_path, "T-1")
    before = listing(tmp_path)
    with pytest.raises(ValueError):
        claim_next(tmp_path, "")
    assert listing(tmp_path) == before


def test_ac15_empty_worker_id_raises_even_if_dir_missing(tmp_path):
    with pytest.raises(ValueError):
        claim_next(tmp_path / "nope", "")
    assert not (tmp_path / "nope").exists()


def test_ac16_naive_now_raises_and_keeps_claims(tmp_path):
    make_task(tmp_path, "T-1")
    make_claim(tmp_path, "T-1", BASE)
    (tmp_path / "T-2.claim").write_text("{not json")
    before = listing(tmp_path)
    with pytest.raises(ValueError):
        release_stale(tmp_path, 3600, datetime(2026, 1, 1))
    assert (tmp_path / "T-1.claim").exists()
    assert listing(tmp_path) == before
