"""File-based task queue with atomic claims."""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("factory.queue")

RELEASE_LOCK_TIMEOUT_S = 300


@dataclass
class Task:
    id: str
    created_at: datetime
    depends_on: list[str]
    status: str  # ready | in-progress | done | blocked


def _parse_task(path: Path) -> Task:
    data = json.loads(path.read_text(encoding="utf-8"))
    created_at = datetime.fromisoformat(data["created_at"])
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError("created_at has no timezone")
    depends_on = data["depends_on"]
    if not isinstance(depends_on, list):
        raise TypeError("depends_on must be a list")
    task_id = data["id"]
    status = data["status"]
    if not isinstance(task_id, str) or not isinstance(status, str):
        raise TypeError("id and status must be strings")
    if task_id != path.stem:
        raise ValueError(f"id {task_id!r} does not match file name")
    return Task(id=task_id, created_at=created_at, depends_on=list(depends_on), status=status)


def _load_tasks(queue_dir: Path) -> list[Task]:
    tasks = []
    for path in sorted(queue_dir.glob("*.json")):
        try:
            tasks.append(_parse_task(path))
        except Exception as exc:  # unreadable or incomplete task file
            log.warning("skipping unreadable task file %s: %s", path.name, exc)
    return tasks


def claim_next(queue_dir: Path, worker_id: str) -> Task | None:
    if not isinstance(worker_id, str) or not worker_id:
        raise ValueError("worker_id must be a non-empty string")
    queue_dir = Path(queue_dir)
    if not queue_dir.is_dir():
        return None

    tasks = _load_tasks(queue_dir)
    done = {t.id for t in tasks if t.status == "done"}
    ready = [
        t
        for t in tasks
        if t.status == "ready"
        and all(dep in done for dep in t.depends_on)
        and not (queue_dir / f"{t.id}.claim").exists()
    ]
    ready.sort(key=lambda t: (t.created_at, t.id))

    for task in ready:
        claim_path = queue_dir / f"{task.id}.claim"
        fd, tmp_name = tempfile.mkstemp(
            dir=queue_dir, prefix=f".{task.id}.", suffix=".claimtmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(
                    {"worker": worker_id, "claimed_at": datetime.now(timezone.utc).isoformat()},
                    f,
                )
            os.chmod(tmp_name, 0o644)
            try:
                os.link(tmp_name, claim_path)
            except FileExistsError:
                continue
            return task
        finally:
            try:
                os.unlink(tmp_name)
            except OSError as exc:
                log.warning("could not remove temporary file %s: %s", tmp_name, exc)
    return None


def _lock_is_fresh(lock_path: Path, now: datetime) -> bool | None:
    """True: respect the lock. False: old or unusable, break it. None: it vanished."""
    try:
        with open(lock_path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("cannot read release lock %s: %s", lock_path.name, exc)
        return True
    try:
        locked_at = datetime.fromisoformat(json.loads(text)["locked_at"])
        if locked_at.tzinfo is None or locked_at.utcoffset() is None:
            raise ValueError("locked_at has no timezone")
        return (now - locked_at).total_seconds() <= RELEASE_LOCK_TIMEOUT_S
    except Exception:
        return False


def _take_release_lock(queue_dir: Path, now: datetime) -> Path | None:
    """Create .release.lock; return its path, or None if another releaser holds it."""
    lock_path = queue_dir / ".release.lock"
    fd, tmp_name = tempfile.mkstemp(dir=queue_dir, prefix=".release.", suffix=".claimtmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "locked_at": now.isoformat()}, f)
        os.chmod(tmp_name, 0o644)
        try:
            os.link(tmp_name, lock_path)
            return lock_path
        except FileExistsError:
            pass
        fresh = _lock_is_fresh(lock_path, now)
        if fresh:
            return None
        try:
            if fresh is False:
                log.warning("breaking old or unusable release lock %s", lock_path.name)
            os.unlink(lock_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("cannot delete old release lock %s: %s", lock_path.name, exc)
            return None
        try:
            os.link(tmp_name, lock_path)
        except FileExistsError:
            return None
        return lock_path
    finally:
        try:
            os.unlink(tmp_name)
        except OSError as exc:
            log.warning("could not remove temporary file %s: %s", tmp_name, exc)


def release_stale(
    queue_dir: Path, max_age_s: int = 3600, now: datetime | None = None
) -> list[str]:
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must carry a timezone")
    queue_dir = Path(queue_dir)
    if not queue_dir.is_dir():
        return []

    lock_path = _take_release_lock(queue_dir, now)
    if lock_path is None:
        return []
    try:
        return _release_claims(queue_dir, max_age_s, now)
    finally:
        try:
            os.unlink(lock_path)
        except OSError as exc:
            log.warning("could not remove release lock %s: %s", lock_path.name, exc)


def _release_claims(queue_dir: Path, max_age_s: int, now: datetime) -> list[str]:
    released = []
    for path in sorted(queue_dir.glob("*.claim")):
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError as exc:
            log.warning("keeping claim %s: cannot read it (%s)", path.name, exc)
            continue
        try:
            claimed_at = datetime.fromisoformat(json.loads(text)["claimed_at"])
            if claimed_at.tzinfo is None or claimed_at.utcoffset() is None:
                raise ValueError("claimed_at has no timezone")
            stale = (now - claimed_at).total_seconds() > max_age_s
        except Exception as exc:
            log.warning("treating claim %s as stale: unusable (%s)", path.name, exc)
            stale = True
        if stale:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                log.warning("keeping stale claim %s: cannot delete it (%s)", path.name, exc)
                continue
            released.append(path.stem)
    return released
