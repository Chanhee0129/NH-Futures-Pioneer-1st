"""Collect official disclosure documents (투자설명서, 간이투자설명서, 신탁계약서, KRX index methodology).

Documents are copyrighted; the PDFs and their full text stay in data/raw (git-ignored). Only document metadata
(URL, SHA-256, page count, dates) and short evidence spans go into tracked artifacts.
Plain GET/POST only, TLS verified; sources that need tokens, solve challenges or reject plain requests are skipped
and recorded (SOL token download, KODEX Cloudflare, KIWOOM TLS failure).

Output: artifacts/disclosures/document_registry.json ; text per page in data/raw/docs_text/<doc_id>.json
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import quote, unquote

import fitz  # PyMuPDF

from etf_flow_lab.data.collectors.http import PoliteFetcher
from etf_flow_lab.settings import ARTIFACTS, RAW, now_kst_iso, write_json

DOC_DIR = RAW / "docs"
TEXT_DIR = RAW / "docs_text"
REG = ARTIFACTS / "disclosures" / "document_registry.json"

STATIC_DOCS = [
    # (etf_code, doc_type, url, split)
    ("0198B0", "PROSPECTUS", "https://api.hanaam.com/content/legacy-etf/etf/6a6beed2e701f.pdf", "eval"),
    ("0198B0", "TRUST_DEED", "https://api.hanaam.com/content/legacy-etf/etf/6a14fd21b33f3.pdf", "eval"),
    ("0198B0", "SUMMARY_PROSPECTUS", "https://api.hanaam.com/content/legacy-etf/etf/6a6beed2e70ac.pdf", "eval"),
    ("0198D0", "PROSPECTUS", "https://api.hanaam.com/content/legacy-etf/etf/6a6bef475d263.pdf", "eval"),
    ("0198D0", "TRUST_DEED", "https://api.hanaam.com/content/legacy-etf/etf/6a14ff4eb0373.pdf", "eval"),
    ("0198D0", "SUMMARY_PROSPECTUS", "https://api.hanaam.com/content/legacy-etf/etf/6a6bef475d302.pdf", "eval"),
    ("0195R0", "PROSPECTUS", "https://investments.miraeasset.com/tigeretf/upload/etf/20260716014650004000.pdf", "dev"),
    ("0195S0", "PROSPECTUS", "https://investments.miraeasset.com/tigeretf/upload/etf/20260716014738004625.pdf", "eval"),
]
ACE_FUNDS = {"0194M0": "K55101EV7093", "0194T0": "K55101EV7101"}
PLUS_PAGES = {"0193K0": "006405", "0193L0": "006406"}
KRX_METHOD_SEQ = {267: "KRX 단일종목 선물 지수 방법론"}

DOC_TYPE_PATTERNS = [("간이투자설명서", "SUMMARY_PROSPECTUS"), ("투자설명서", "PROSPECTUS"), ("신탁계약서", "TRUST_DEED"),
                     ("집합투자규약", "TRUST_DEED")]


def _doc_type(name: str) -> str | None:
    for pat, t in DOC_TYPE_PATTERNS:
        if pat in name:
            return t
    return None


def _save_pdf(content: bytes, etf: str, doc_type: str, url: str) -> dict | None:
    if not content.startswith(b"%PDF"):
        return None
    sha = hashlib.sha256(content).hexdigest()
    doc_id = f"{etf}_{doc_type}_{sha[:10]}"
    path = DOC_DIR / f"{doc_id}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    pages = []
    with fitz.open(path) as pdf:
        meta = pdf.metadata or {}
        for i, page in enumerate(pdf, start=1):
            pages.append({"page": i, "text": page.get_text("text")})
    TEXT_DIR.mkdir(parents=True, exist_ok=True)
    (TEXT_DIR / f"{doc_id}.json").write_text(json.dumps({"doc_id": doc_id, "pages": pages}, ensure_ascii=False),
                                             encoding="utf-8")
    first = " ".join(p["text"] for p in pages[:3])
    dates = re.findall(r"(20\d{2})\s*[.년-]\s*(\d{1,2})\s*[.월-]\s*(\d{1,2})", first)
    return {"doc_id": doc_id, "etf_code": etf, "doc_type": doc_type, "url": url, "sha256": sha,
            "bytes": len(content), "pages": len(pages), "pdf_creation": meta.get("creationDate"),
            "pdf_mod": meta.get("modDate"),
            "dates_on_cover": sorted({f"{y}-{int(m):02d}-{int(d):02d}" for y, m, d in dates})[:6],
            "text_chars": sum(len(p["text"]) for p in pages), "fetched_at": now_kst_iso(),
            "license": "copyrighted official disclosure; not redistributed (raw text git-ignored)"}


def main():
    f = PoliteFetcher(min_interval=1.5, timeout=(8, 90))
    registry, failures = [], []

    def take(etf, doc_type, url, split, method="GET", data=None):
        res = f.fetch(url, method=method, data=data)
        rec = _save_pdf(res.content, etf, doc_type, url) if res.status == 200 else None
        if rec:
            rec["split"] = split
            registry.append(rec)
        else:
            failures.append({"etf": etf, "doc_type": doc_type, "url": url, "status": res.status})

    for etf, t, url, split in STATIC_DOCS:
        take(etf, t, url, split)

    for etf, fund in ACE_FUNDS.items():
        res, js = f.json(f"https://papi.aceetf.co.kr/api/funds/{fund}/documents")
        items = js if isinstance(js, list) else (js or {}).get("documentList") or (js or {}).get("documents") or []
        found = 0
        for it in items if isinstance(items, list) else []:
            blob = json.dumps(it, ensure_ascii=False)
            urls = re.findall(r"https?://[^\"\s]+\.pdf", blob)
            t = _doc_type(blob)
            if urls and t:
                found += 1
                take(etf, t, urls[0], "dev" if etf == "0194M0" else "eval")
        if not found:
            failures.append({"etf": etf, "doc_type": "ACE_DOC_LIST", "status": res.status,
                             "note": str(js)[:300] if js else "no json"})

    for etf, n in PLUS_PAGES.items():
        res = f.fetch(f"https://www.plusetf.co.kr/product/detail?n={n}")
        html = res.content.decode("utf-8", errors="replace")
        links = sorted(set(re.findall(r"/upload/fund/[^\"'<>]+?\.pdf", html)))
        got = 0
        for link in links:
            name = unquote(link)
            t = _doc_type(name)
            if t:
                got += 1
                take(etf, t, "https://www.plusetf.co.kr" + quote(unquote(link)), "dev")
        if not got:
            failures.append({"etf": etf, "doc_type": "PLUS_DOC_LIST", "status": res.status, "links": links[:10]})

    for seq, title in KRX_METHOD_SEQ.items():
        otp = f.fetch("https://index.krx.co.kr/contents/COM/GenerateOTP.jspx",
                      params={"name": "fileDown", "filetype": "att", "url": "/IDX/01/0111/01110600/mkd01110600_02",
                              "seq": str(seq), "lang": "ko"}, use_cache=False)
        code = otp.content.decode("utf-8", errors="replace").strip() if otp.status == 200 else ""
        if code:
            res = f.fetch("https://file.krx.co.kr/download.jspx", method="POST", data={"code": code}, use_cache=False)
            rec = _save_pdf(res.content, "KRX_INDEX", "INDEX_METHODOLOGY", f"index.krx.co.kr methodology seq={seq}")
            if rec:
                rec.update(split="eval", title=title)
                registry.append(rec)
                continue
        failures.append({"etf": "KRX_INDEX", "doc_type": "INDEX_METHODOLOGY", "seq": seq, "status": otp.status})

    write_json(REG, {"generated_at": now_kst_iso(), "documents": registry, "failures": failures,
                     "skipped_sources": {
                         "KODEX (samsungfund.com)": "Cloudflare challenge / HTTP 429 — not bypassed",
                         "KIWOOM (kiwoometf.com)": "TLS certificate verification failure — not bypassed; its index "
                                                   "methodology is the KRX document collected here",
                         "SOL (soletf.com)": "document download requires a session token — not used",
                         "RISE (kbam.co.kr)": "attachment URLs not fully known; not guessed"}})
    print(f"documents {len(registry)} failures {len(failures)}")
    for r in registry:
        print(r["doc_id"], r["doc_type"], r["pages"], r["dates_on_cover"][:3])
    for x in failures:
        print("FAIL", x)


if __name__ == "__main__":
    main()
