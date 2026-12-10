#!/usr/bin/env python3
"""mochi context guard: a Claude Code UserPromptSubmit hook.

Before each of your messages reaches the agent, this reads how big the conversation has
become (from Claude Code's own session log) and, past the limits in .mochi/mochi.json,
adds a short note telling the agent to finish up and hand off to a fresh session.
It never blocks your message and never sends anything anywhere.
"""
import json
import os
import sys
from pathlib import Path


def last_context(path: str):
    """Tokens the model read on its most recent call: the size of the conversation."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 2_000_000))
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(data.splitlines()):
        if '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        u = (e.get("message") or {}).get("usage")
        if e.get("type") == "assistant" and u:
            return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    return None


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    ctx = last_context(data.get("transcript_path") or "")
    if not ctx:
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
    cfg = {"contextWarnTokens": 200000, "contextStopTokens": 350000}
    try:
        cfg.update(json.loads((root / ".mochi" / "mochi.json").read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        pass
    warn, stop = int(cfg["contextWarnTokens"]), int(cfg["contextStopTokens"])
    size = f"about {ctx // 1000}k tokens"
    if ctx >= stop:
        print(f"[mochi] This conversation is {size}, past the {stop // 1000}k stop level in .mochi/mochi.json. "
              "Every step re-reads all of it, so each step now costs several times what it would in a fresh session. "
              "Don't start new work here: finish or pause the current step, run `python3 .mochi/mochi.py close`, "
              "update .mochi/handoff.md, and tell the user to start a new session and run `mochi start`.")
    elif ctx >= warn:
        print(f"[mochi] This conversation is {size} (warning level {warn // 1000}k). Finish the current task, "
              "then run `python3 .mochi/mochi.py close`, update .mochi/handoff.md, and suggest the user starts "
              "a new session for the next task.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
