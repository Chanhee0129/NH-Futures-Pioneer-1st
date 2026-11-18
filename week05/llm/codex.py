"""Real model calls through the local Codex CLI (ChatGPT login, no API key in this repo).

Same call pattern as agent A's ``riskcollector.codex_provider`` (tools disabled, read-only
sandbox, ephemeral, output schema). The provider stamps ``decision_id`` (= call id) and
``decision_time`` (= receipt time) because the model cannot know wall-clock time; every
other field comes from the model and is validated by ``llm.engine.validate``.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from week05.llm.engine import SCHEMA, SYSTEM

DEFAULT_EXE = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1111.2228.0_x64__2p2nqsd0c76g0\app\resources\codex.exe"
DISABLED = ("shell_tool", "apps", "plugins", "remote_plugin", "hooks", "multi_agent", "browser_use",
            "browser_use_external", "computer_use", "in_app_browser", "image_generation", "view_image",
            "code_mode_host", "memories", "skill_search", "workspace_dependencies", "goals", "sleep_tool", "shell_snapshot")
STRIP = {"format", "minLength", "maxLength", "uniqueItems", "minItems", "maxItems", "minimum", "maximum", "$schema"}


def wire_schema(schema=SCHEMA):
    def walk(node):
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items() if k not in STRIP}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(copy.deepcopy(schema))


def clean_env():
    return {k: v for k, v in os.environ.items() if k.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY", "NH_APP_KEY", "NH_APP_SECRET"}}


class CodexProvider:
    name = "codex_cli"

    def __init__(self, root, exe=None, model=None, effort=None):
        self.exe = exe or os.environ.get("CODEX_EXECUTABLE") or shutil.which("codex") or DEFAULT_EXE
        if not Path(self.exe).exists():
            raise ValueError("LLM_NOT_CONFIGURED: codex executable not found")
        self.root = Path(root)
        self.model = model or os.environ.get("CODEX_MODEL")
        self.effort = effort or os.environ.get("CODEX_REASONING_EFFORT", "low")
        self.calls = []

    def complete(self, packet, timeout):
        call_id = "codex_" + uuid.uuid4().hex
        d = self.root / "codex_calls" / call_id
        d.mkdir(parents=True)
        (d / "schema.json").write_text(json.dumps(wire_schema()), encoding="utf-8")
        argv = [self.exe, "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                "--json", "--color", "never", "--cd", str(d), "--output-schema", str(d / "schema.json"),
                "--output-last-message", str(d / "answer.json"), "-c", 'forced_login_method="chatgpt"',
                "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0", "-c", 'approval_policy="never"',
                "-c", "model_reasoning_effort=" + json.dumps(self.effort)]
        for f in DISABLED:
            argv += ["--disable", f]
        if self.model:
            argv += ["--model", self.model]
        argv.append("-")
        prompt = json.dumps({"system": SYSTEM, "instructions": "Decide using only this as_of packet. "
                             "decision_id and decision_time are stamped by the caller; put any placeholder. "
                             "evidence_refs must list 1 or more keys of packet.evidence. reason must be one of "
                             "packet.allowed_reasons. ENTER_* only when a packet candidate has that side and "
                             "strategy_type and expected_holding_minutes equal to its holding_minutes; quantity 1. "
                             "NO_TRADE/HOLD: side FLAT, quantity 0, strategy_type none, expected_holding_minutes 0.",
                             "packet": packet}, ensure_ascii=False)
        started = datetime.now(timezone.utc)
        p = subprocess.Popen(argv, cwd=d, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, err = p.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill(); p.communicate(timeout=10)
            raise TimeoutError("CODEX_TIMEOUT")
        received = datetime.now(timezone.utc)
        answer = (d / "answer.json").read_text(encoding="utf-8-sig") if (d / "answer.json").exists() else ""
        usage = None
        for line in out.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "turn.completed":
                usage = e.get("usage")
        record = {"call_id": call_id, "provider": self.name, "model_requested": self.model or "codex default",
                  "reasoning_effort": self.effort, "started_at": started.isoformat(), "received_at": received.isoformat(),
                  "latency_ms": round((received - started).total_seconds() * 1000), "exit_code": p.returncode,
                  "usage": usage, "raw_answer": answer, "real_model_call": True}
        (d / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        self.calls.append(record)
        if p.returncode != 0 or not answer.strip():
            raise RuntimeError("CODEX_FAILED")
        value = json.loads(answer)
        value["decision_id"] = call_id
        value["decision_time"] = received.isoformat()
        value["event_id"] = packet["event_id"]
        return value
