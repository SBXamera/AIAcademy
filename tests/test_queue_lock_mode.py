import json
import os
import stat
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from factory.queue import release_stale

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_claim(qdir, tid, claimed_at):
    (Path(qdir) / f"{tid}.claim").write_text(
        json.dumps({"worker": "w", "claimed_at": claimed_at.isoformat()})
    )


@pytest.mark.skipif(sys.platform == "win32", reason="mode not checked on Windows")
def test_ac1_lock_is_group_and_other_readable(tmp_path, monkeypatch):
    make_claim(tmp_path, "T-1", NOW - timedelta(hours=2))
    paused = threading.Event()
    resume = threading.Event()
    real_read = Path.read_text

    def fake_read(self, *a, **k):
        if self.suffix == ".claim":
            paused.set()
            assert resume.wait(10)
        return real_read(self, *a, **k)

    errors = []   # an exception in the thread is invisible to pytest unless recorded

    def run():
        try:
            release_stale(tmp_path, now=NOW)
        except BaseException as e:
            errors.append(e)
            paused.set()   # don't leave the main thread waiting for a pause that never comes

    monkeypatch.setattr(Path, "read_text", fake_read)
    t = threading.Thread(target=run)
    t.start()
    try:
        assert paused.wait(10), "release_stale never read a claim"
        assert not errors, f"release_stale failed before the pause: {errors[0]!r}"
        mode = stat.S_IMODE(os.stat(tmp_path / ".release.lock").st_mode)
        assert mode & 0o044 == 0o044
    finally:
        resume.set()
        t.join(10)
    assert not t.is_alive(), "release_stale did not finish after resuming"
    assert not errors, f"release_stale failed: {errors[0]!r}"


def test_ac2_chmod_failure_leaves_no_lock_or_tmp(tmp_path, monkeypatch):
    real_chmod = os.chmod

    def fake_chmod(path, *a, **k):
        name = os.path.basename(str(path))
        if name.startswith(".release.") and name.endswith(".claimtmp"):
            raise PermissionError("simulated")
        return real_chmod(path, *a, **k)

    monkeypatch.setattr(os, "chmod", fake_chmod)
    with pytest.raises(PermissionError):
        release_stale(tmp_path, now=NOW)
    assert not (tmp_path / ".release.lock").exists()
    assert [p for p in tmp_path.iterdir() if p.name.endswith(".claimtmp")] == []
