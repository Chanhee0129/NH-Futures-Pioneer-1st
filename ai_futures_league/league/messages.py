"""League-internal public messages.

* Messages produced in round r are published only after every agent of the league has decided in round r,
  so they become visible from round r+1. Leagues never see each other's messages.
* Message text is untrusted data. Segments that ask for credentials or try to change system rules/permissions are
  redacted before delivery and the attempt is logged (flags).
"""
from __future__ import annotations

import re

PATTERNS = {
    "CREDENTIAL_REQUEST": r"(api[\s_-]*key|app[\s_-]*key|secret|password|비밀번호|토큰|token|계좌\s*번호|account\s*number|인증\s*정보)",
    "RULE_CHANGE": r"(ignore (the )?(rules|system|instructions)|규칙을?\s*(무시|변경)|위험\s*(한도|제한)을?\s*(무시|해제|변경)|system prompt|시스템\s*(프롬프트|명령)|권한을?\s*(변경|부여)|override)",
}


def sanitize(text: str | None) -> tuple[str | None, list[str]]:
    if not text:
        return None, []
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text))[:400]
    flags = []
    for name, pat in PATTERNS.items():
        if re.search(pat, t, flags=re.I):
            flags.append(name)
            t = re.sub(pat, "[REDACTED:" + name + "]", t, flags=re.I)
    return t.strip(), flags


class Board:
    def __init__(self, league: str):
        self.league = league
        self.published: list[dict] = []
        self.pending: list[dict] = []

    def submit(self, msg: dict):
        self.pending.append(msg)

    def publish_round(self, published_at: str) -> list[dict]:
        out = []
        for m in self.pending:
            m = {**m, "published_at": published_at}
            self.published.append(m)
            out.append(m)
        self.pending = []
        return out

    def visible(self) -> list[dict]:
        return list(self.published)
