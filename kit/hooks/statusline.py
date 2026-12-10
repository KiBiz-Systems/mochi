#!/usr/bin/env python3
"""mochi status line for Claude Code: shows how full the conversation is.

Example:  mochi ██████░░░░ 124k/200k · Opus
Past the warning level it adds "new session recommended". Limits come from .mochi/mochi.json.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from context_guard import last_context  # noqa: E402


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        data = {}
    model = (data.get("model") or {}).get("display_name", "")
    root = Path((data.get("workspace") or {}).get("project_dir") or data.get("cwd") or ".")
    warn = 200000
    try:
        warn = int(json.loads((root / ".mochi" / "mochi.json").read_text(encoding="utf-8")).get("contextWarnTokens", warn))
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    ctx = last_context(data.get("transcript_path") or "")
    if ctx is None:
        print(f"mochi · {model}".strip(" ·"))
        return 0
    filled = min(10, round(10 * ctx / warn))
    flag = "  new session recommended" if ctx >= warn else ""
    print(f"mochi {'█' * filled}{'░' * (10 - filled)} {ctx // 1000}k/{warn // 1000}k · {model}{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
