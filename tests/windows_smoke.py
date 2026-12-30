"""Set up, sync and report on a Windows machine, in a throwaway home folder."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "ccfleet"
RECORD = {"type": "assistant", "timestamp": "2026-01-02T03:04:05Z", "requestId": "r", "sessionId": "s",
          "message": {"id": "m", "model": "claude-opus-4-5", "content": [{"type": "text", "text": "SECRET"}],
                      "usage": {"input_tokens": 1000, "output_tokens": 500}}}


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = dict(os.environ, HOME=home, USERPROFILE=home)
        session = Path(home, ".claude", "projects", "demo", "s.jsonl")
        session.parent.mkdir(parents=True)
        session.write_text(json.dumps(RECORD) + "\n", encoding="utf-8")

        def ccfleet(*args):
            done = subprocess.run([sys.executable, str(TOOL)] + list(args), env=env, text=True, encoding="utf-8",
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
            print("$ ccfleet", *args, "->", done.returncode, "\n" + done.stdout[-2500:], done.stderr[-2500:], flush=True)
            if done.returncode:
                sys.exit("failed: ccfleet " + " ".join(args))
            return done.stdout

        ccfleet("setup", "--yes", "--local", "--device", "box", "--sync", "manual")
        status = json.loads(ccfleet("status", "--json"))
        assert status["configured"] and status["edition"] == "full", status
        assert json.loads(ccfleet("daily", "--json", "--offline"))["totals"]["totalTokens"] == 1500
        ccfleet("sync")
        ccfleet("capture")
        ccfleet("doctor")
        ccfleet("status")
        ccfleet("demo")
        stored = "".join(p.read_text(encoding="utf-8", errors="replace") for p in
                         Path(home, ".local", "share", "ccfleet", "data", "devices").rglob("*.jsonl"))
        assert '"output_tokens":500' in stored and "SECRET" not in stored


if __name__ == "__main__":
    main()
