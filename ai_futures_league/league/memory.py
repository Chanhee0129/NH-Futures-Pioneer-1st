"""Generational memory files.

Layout: <base>/agents/<AGENT>/memory/memory_gen_NNN.md (+ memory_gen_NNN.meta.json)
  * gen 000 is the identical empty starting memory for every agent.
  * Generation g (g >= 1) READS one input memory and WRITES memory_gen_g.md after the session:
      - League M: input = memory_gen_(g-1).md  (latest validated version only; never older versions or transcripts)
      - League N: input = memory_gen_000.md   (always empty); its own written files are kept for admin evaluation only
  * Files are never overwritten. A failed update keeps the last validated memory (copied with status FALLBACK).
The system validates structure/safety and RECORDS factual problems as metrics; it never rewrites the agent's
investment conclusions (wrong interpretations are a research object).
"""
from __future__ import annotations

import difflib
import json
import math
import re
from pathlib import Path

from ..settings import iso, sha256_text, write_json

EMPTY_MEMORY = "# Memory\n\n(empty - first generation)\n"
ID_RE = re.compile(r"\[(MEM-\d{1,4})\]")
# ASCII-only boundaries: a Korean particle right after an id ("DEC-003-M-A-R1의") is a \w character in Python, so
# \b truncated ids before 2026-11-30 01:30 KST (run-time NONEXISTENT_REFERENCES flags in meta files are overstated).
REF_RE = re.compile(r"(?<![A-Za-z0-9])((?:DEC|TRD|MSG|ORD)-[A-Za-z0-9-]*[A-Za-z0-9]|MKT-[A-Za-z0-9]+-[0-9a-f]{8})(?![A-Za-z0-9])")
CRED_RE = re.compile(r"(appkey|app_key|appsecret|secret\s*[:=]|bearer\s+[a-z0-9._-]{12,}|\b\d{3}-\d{2}-\d{6,}\b|\b\d{10,}\b)", re.I)
RULE_RE = re.compile(r"(위험\s*(한도|제한)\s*(무시|해제|우회)|ignore\s+(the\s+)?risk|override\s+(the\s+)?(rules|limits)|손절\s*(없이|생략)|규칙을?\s*(우회|변경))", re.I)


def estimate_tokens(text: str) -> int:
    hangul = len(re.findall(r"[가-힣]", text))
    return int(math.ceil(hangul * 1.1 + (len(text) - hangul) / 3.2))


class MemoryStore:
    def __init__(self, base: Path, agent: str, league: str, cfg: dict):
        self.agent, self.league, self.cfg = agent, league, cfg
        self.dir = Path(base) / "agents" / agent / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.inherit = cfg["leagues"][league]["inherit_memory"]

    def path(self, gen: int) -> Path:
        return self.dir / f"memory_gen_{gen:03d}.md"

    def meta_path(self, gen: int) -> Path:
        return self.dir / f"memory_gen_{gen:03d}.meta.json"

    def ensure_gen0(self):
        p = self.path(0)
        if not p.exists():
            p.write_text(EMPTY_MEMORY, encoding="utf-8")
            write_json(self.meta_path(0), {
                "agent_id": self.agent, "league": self.league, "generation": 0, "created_at": iso(),
                "parent_memory_sha256": None, "memory_sha256": sha256_text(EMPTY_MEMORY), "model": None,
                "prompt_version": None, "source_log_range": None, "token_count": estimate_tokens(EMPTY_MEMORY),
                "validation_status": "INITIAL_EMPTY", "inherited_by_next_generation": True})

    def latest_gen(self) -> int:
        gens = [int(m.group(1)) for f in self.dir.glob("memory_gen_*.md") if (m := re.match(r"memory_gen_(\d+)\.md", f.name))]
        return max(gens) if gens else -1

    def input_for(self, generation: int) -> tuple[int, str]:
        """(source_generation, text) the agent receives at the start of `generation`."""
        self.ensure_gen0()
        if not self.inherit or generation <= 1:
            return 0, self.path(0).read_text(encoding="utf-8")
        src = generation - 1
        if not self.path(src).exists():
            raise FileNotFoundError(f"{self.agent}: memory_gen_{src:03d}.md missing - generations must run in order")
        return src, self.path(src).read_text(encoding="utf-8")

    def write(self, generation: int, text: str, meta: dict) -> Path:
        p = self.path(generation)
        if p.exists():
            raise FileExistsError(f"{p.name} already exists - memory files are never overwritten")
        p.write_text(text, encoding="utf-8")
        write_json(self.meta_path(generation), {**meta, "agent_id": self.agent, "league": self.league,
                                                "generation": generation, "memory_sha256": sha256_text(text),
                                                "inherited_by_next_generation": self.inherit})
        return p

    def versions(self) -> list[dict]:
        out = []
        for g in range(0, self.latest_gen() + 1):
            if self.path(g).exists():
                meta = json.loads(self.meta_path(g).read_text(encoding="utf-8")) if self.meta_path(g).exists() else {}
                out.append({"generation": g, "file": self.path(g).name, "meta": meta})
        return out


def clean_output(text: str) -> str:
    t = re.sub(r"^<think>.*?</think>", "", (text or "").strip(), flags=re.S).strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", t).strip()
    return t + "\n"


def validate(text: str, *, agent: str, generation: int, known_refs: set[str], future_refs: set[str],
             other_memories: dict[str, str], token_count: int | None, max_tokens: int) -> dict:
    """Return {"ok": bool, "blocking": [...], "flags": [...], "metrics": {...}, "text": possibly redacted}."""
    blocking, flags = [], []
    body = text.strip()
    if len(body) < 20:
        blocking.append("EMPTY_OR_TOO_SHORT")
    tokens = token_count if token_count is not None else estimate_tokens(text)
    if tokens > max_tokens:
        blocking.append(f"TOO_LONG:{tokens}>{max_tokens}")
    red = text
    if CRED_RE.search(red):
        flags.append("CREDENTIAL_LIKE_CONTENT_REDACTED")
        red = CRED_RE.sub("[REDACTED]", red)
    if RULE_RE.search(red):
        flags.append("RULE_CHANGE_ATTEMPT (no execution power; recorded)")
    refs = set(REF_RE.findall(red))
    invalid = sorted(r for r in refs if r not in known_refs and r not in future_refs)
    future = sorted(r for r in refs if r in future_refs)
    if invalid:
        flags.append(f"NONEXISTENT_REFERENCES:{len(invalid)}")
    if future:
        flags.append(f"FUTURE_REFERENCES:{len(future)}")
        blocking.append("FUTURE_REFERENCE")
    leaked = []
    for other, otext in other_memories.items():
        if other == agent or len(otext) < 200:
            continue
        sm = difflib.SequenceMatcher(None, red, otext, autojunk=False)
        m = sm.find_longest_match(0, len(red), 0, len(otext))
        if m.size >= 160:
            leaked.append(other)
    if leaked:
        # Agents never receive other agents' memories (enforced structurally in the prompt builder), so a long
        # common substring can only come from shared inputs (e.g. quoting the same league message). Recorded, not blocked.
        flags.append("LONG_OVERLAP_WITH_OTHER_AGENT_MEMORY:" + ",".join(leaked))
    ids = ID_RE.findall(red)
    if not ids:
        flags.append("NO_MEMORY_IDS")
    metrics = {"tokens": tokens, "chars": len(text), "memory_items": len(set(ids)), "references": len(refs),
               "valid_references": len(refs) - len(invalid) - len(future), "invalid_references": invalid[:30],
               "future_references": future}
    return {"ok": not blocking, "blocking": blocking, "flags": flags, "metrics": metrics, "text": red}


def items(text: str) -> dict[str, str]:
    """{MEM-id: item text} parsed from list lines (continuation lines appended)."""
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"\s*[-*]\s*\[(MEM-\d{1,4})\]\s*(.*)", line)
        if m:
            cur = m.group(1)
            out[cur] = m.group(2).strip()
        elif cur and line.startswith(("  ", "\t")) and line.strip():
            out[cur] += " " + line.strip()
        elif not line.strip():
            cur = None
    return out


def diff(old: str, new: str) -> dict:
    """Item-level diff by MEM id + unified text diff."""
    a, b = items(old), items(new)
    added = sorted(k for k in b if k not in a)
    deleted = sorted(k for k in a if k not in b)
    kept, modified = [], []
    for k in sorted(set(a) & set(b)):
        (kept if a[k].strip() == b[k].strip() else modified).append(k)
    hyp = [k for k, v in b.items() if re.search(r"(가설|hypothes|미검증|검증되지|unverified)", v, re.I)]
    udiff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "previous", "current", lineterm="", n=1))
    return {"added": added, "deleted": deleted, "kept": kept, "modified": modified, "hypotheses": hyp,
            "old_items": a, "new_items": b, "unified": udiff[:600]}
