"""Record a scripted SAM agent session in a pseudo-terminal.

Drives the real `./sam agent` TUI (pi) the way a person would: types each query character by
character, waits until the agent is idle, answers approval dialogs, and writes

  <out>.cast       asciicast v2 (terminal output with timing, plus "m" marker events)
  <out>.events.json  steps (when each query was sent and finished) and the pi session file used

Usage: demo/.pixi/envs/default/bin/python demo/record.py SCENARIO.json OUT_PREFIX
Scenarios: demo/scenarios/<set>/*.json (format: docs/DEMO.md, section 5).
"""

from __future__ import annotations

import codecs
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import sys
import termios
import time

import pyte

SPINNER = re.compile(r"[⠀-⣿]")


class Session:
    def __init__(self, cols: int, rows: int, cast_path: str, env: dict, cwd: str):
        self.cols, self.rows = cols, rows
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.cast = open(cast_path, "w", encoding="utf-8")
        self.cast.write(
            json.dumps(
                {
                    "version": 2,
                    "width": cols,
                    "height": rows,
                    "timestamp": int(time.time()),
                    "env": {"TERM": "xterm-256color"},
                }
            )
            + "\n"
        )
        self.t0 = time.time()
        self.last_out = self.t0
        self.last_change = self.t0
        self.prev_sig = ""
        self.alive = True
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execvpe("bash", ["bash", "--noprofile", "--norc", "-i"], env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def now(self) -> float:
        return round(time.time() - self.t0, 4)

    def mark(self, label: str) -> None:
        self.cast.write(json.dumps([self.now(), "m", label], ensure_ascii=False) + "\n")

    def signature(self) -> str:
        """Screen text without the spinner glyphs and running counters, to tell real changes from animation."""
        text = "\n".join(self.screen.display)
        text = SPINNER.sub("", text)
        text = re.sub(r"\d+(\.\d+)?s\b", "", text)  # elapsed-seconds counters
        text = re.sub(r"\d+:\d\d", "", text)
        return text

    def pump(self, seconds: float) -> None:
        end = time.time() + seconds
        while self.alive:
            left = end - time.time()
            if left <= 0:
                break
            r, _, _ = select.select([self.fd], [], [], min(left, 0.05))
            if not r:
                continue
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                self.alive = False
                break
            if not data:
                self.alive = False
                break
            self.stream.feed(data)
            # incremental decoding keeps UTF-8 sequences split across reads intact
            text = self.decoder.decode(data)
            if text:
                self.cast.write(json.dumps([self.now(), "o", text], ensure_ascii=False) + "\n")
            self.last_out = time.time()
            sig = self.signature()
            if sig != self.prev_sig:
                self.prev_sig = sig
                self.last_change = time.time()

    def send(self, data: str | bytes) -> None:
        os.write(self.fd, data.encode() if isinstance(data, str) else data)

    def type(self, text: str, cps: float = 22.0) -> None:
        for ch in text:
            self.send(ch)
            self.pump(1.0 / cps * (2.2 if ch in " ,.?" else 1.0))

    def contains(self, needle: str) -> bool:
        return any(needle in line for line in self.screen.display)

    def dump(self, tag: str = "") -> None:
        print(f"----- {tag} t={self.now():.1f}", file=sys.stderr)
        for line in self.screen.display:
            if line.strip():
                print("  |" + line.rstrip(), file=sys.stderr)
        sys.stderr.flush()


def wait_for(s: Session, needle: str, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end and s.alive:
        s.pump(0.3)
        if s.contains(needle):
            return True
    return False


def wait_agent(s: Session, step: dict, approvals: list[dict]) -> str:
    """Wait until the agent stops producing output; answer approval dialogs on the way."""
    idle = step.get("idle", 4.0)
    timeout = step.get("timeout", 1800)
    start = time.time()
    answered: set[str] = set()
    s.pump(2.0)
    while time.time() - start < timeout and s.alive:
        s.pump(0.5)
        for a in approvals:
            if a["match"] not in answered and s.contains(a["match"]):
                s.dump(f"approval dialog '{a['match']}'")
                s.mark(f"approval:{a['match']}")
                s.pump(a.get("pause", 3.0))  # let viewers read the dialog
                for key in a.get("keys", ["\r"]):
                    s.send(key)
                    s.pump(0.6)
                answered.add(a["match"])
        if time.time() - s.last_out > idle:
            return "idle"
    return "timeout"


def main() -> None:
    scenario = json.load(open(sys.argv[1], encoding="utf-8"))
    out = sys.argv[2]
    cols, rows = scenario.get("cols", 136), scenario.get("rows", 36)
    cwd = os.path.expanduser(scenario["cwd"])
    os.makedirs(cwd, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIXI", "CONDA"))}
    env.update(
        TERM="xterm-256color",
        COLORTERM="truecolor",
        LANG="C.UTF-8",
        LC_ALL="C.UTF-8",
        PS1=scenario.get("ps1", r"\[\e[1;32m\]\w\[\e[0m\] $ "),
        HISTFILE="/dev/null",
        PI_SKIP_VERSION_CHECK="1",
        PATH="/usr/local/bin:/usr/bin:/bin",
    )
    env.update({k: os.path.expanduser(v) for k, v in scenario.get("env", {}).items()})
    sessions_dir = os.path.join(cwd, "output", ".pi-sessions")
    before = set(os.listdir(sessions_dir)) if os.path.isdir(sessions_dir) else set()

    s = Session(cols, rows, out + ".cast", env, cwd)
    steps_log = []
    approvals = scenario.get("approvals", [])
    s.pump(1.0)
    s.send("clear\r")
    s.pump(0.8)
    for i, step in enumerate(scenario["steps"]):
        kind = step["type"]
        entry = {"i": i, "type": kind, "label": step.get("label", ""), "text": step.get("text", ""), "start": s.now()}
        print(f"[{s.now():7.1f}] step {i} {kind}: {step.get('text', '')[:70]}", file=sys.stderr)
        if kind == "pause":
            s.pump(step.get("seconds", 1.0))
        elif kind == "shell":  # type a shell command, wait for it (or for a screen text)
            s.mark(f"step:{i}")
            s.type(step["text"], step.get("cps", 26))
            s.pump(0.4)
            s.send("\r")
            if "wait_text" in step:
                ok = wait_for(s, step["wait_text"], step.get("timeout", 120))
                entry["ok"] = ok
                s.pump(step.get("after", 1.5))
            else:
                s.pump(step.get("after", 1.0))
        elif kind in ("prompt", "command"):
            s.mark(f"step:{i}")
            s.type(step["text"], step.get("cps", 22))
            s.pump(0.6)
            if kind == "command":  # slash command: first Enter takes the completion, second submits
                s.send("\r")
                s.pump(0.5)
                if s.contains(step["text"].split()[0]) and not step.get("single_enter"):
                    s.send("\r")
            else:
                s.send("\r")
            entry["sent"] = s.now()
            entry["result"] = wait_agent(s, step, approvals) if step.get("wait", True) else "nowait"
            entry["end"] = s.now()
            s.pump(step.get("after", 2.0))
        elif kind == "keys":
            for k in step["keys"]:
                s.send(k.encode().decode("unicode_escape"))
                s.pump(step.get("gap", 0.5))
        elif kind == "quit":
            s.send("\x04")  # ctrl+d on an empty editor exits pi
            s.pump(3.0)
        entry["finish"] = s.now()
        steps_log.append(entry)
        s.dump(f"after step {i}")
        if not s.alive:
            break
    s.pump(1.0)
    s.cast.close()
    if s.alive:
        os.kill(s.pid, signal.SIGHUP)
    after = set(os.listdir(sessions_dir)) if os.path.isdir(sessions_dir) else set()
    new_sessions = sorted(os.path.join(sessions_dir, f) for f in after - before)
    json.dump(
        {"scenario": sys.argv[1], "t0": s.t0, "cols": cols, "rows": rows, "steps": steps_log, "sessions": new_sessions},
        open(out + ".events.json", "w"),
        ensure_ascii=False,
        indent=1,
    )
    print(f"done: {out}.cast ({s.now():.0f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
