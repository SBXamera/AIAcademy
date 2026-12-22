"""Test stand-in for the Claude CLI. Never calls the real one.

Behaviour is chosen through environment variables set by the test:
  FAKE_CLAUDE_RECORD  file to write {args, stdin, cwd, pid, child_pid} to (JSON)
  FAKE_CLAUDE_STDOUT  text to print on standard output
  FAKE_CLAUDE_EXIT    exit code (default 0)
  FAKE_CLAUDE_SLEEP   seconds to sleep before printing
  FAKE_CLAUDE_CHILD   if "1", start a child process that sleeps and record its pid
"""
import json
import os
import subprocess
import sys
import time


def _write_record(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def main():
    stdin_text = sys.stdin.buffer.read().decode("utf-8")
    record_path = os.environ.get("FAKE_CLAUDE_RECORD")
    record = {
        "args": sys.argv[1:],
        "stdin": stdin_text,
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "child_pid": None,
    }
    if record_path:
        _write_record(record_path, record)

    if os.environ.get("FAKE_CLAUDE_CHILD") == "1":
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)"]
        )
        record["child_pid"] = child.pid
        if record_path:
            _write_record(record_path, record)

    sleep_s = float(os.environ.get("FAKE_CLAUDE_SLEEP", "0"))
    if sleep_s:
        time.sleep(sleep_s)

    out = os.environ.get("FAKE_CLAUDE_STDOUT", "")
    sys.stdout.buffer.write(out.encode("utf-8"))
    sys.stdout.buffer.flush()
    sys.exit(int(os.environ.get("FAKE_CLAUDE_EXIT", "0")))


if __name__ == "__main__":
    main()
