"""Render findings.jsonl into a Notion-friendly Markdown report (reports/NOTION_ERROR_REPORT.md).

Usage: python -X utf8 -I write_notion_report.py <audit_dir>
"""
import json
import pathlib
import sys

A = pathlib.Path(sys.argv[1])
F = [json.loads(l) for l in open(A / "findings.jsonl", encoding="utf-8")]
BY = {f["id"]: f for f in F}

STATUS_KO = {"CONFIRMED_SDK_BUG": "✅ SDK 버그 확정", "CONFIRMED_DOCUMENTATION_ERROR": "✅ 문서 오류 확정", "CONFIRMED_SPEC_MISMATCH": "✅ 명세≠실응답 확정",
             "SUSPECTED_SERVER_BUG": "🟠 서버 버그 의심", "NEEDS_POLICY_CLARIFICATION": "🟡 정책 확인 필요", "NOT_REPRODUCED": "⚪ 미재현", "DUPLICATE": "⛔ 기존 제보 중복", "NOT_TESTED": "⚪ 미검증"}
SEV_KO = {"high": "🔴 높음", "medium": "🟠 중간", "low": "🟢 낮음"}

GROUPS = [
    ("해외 시세 — 다종목 조회·차트", ["F24", "F02", "F01", "F06", "F27"]),
    ("주문·체결 — 국내", ["F32", "F33", "F08", "F11", "F20", "F34"]),
    ("주문·체결 — 해외", ["F36", "F17", "F25", "F13"]),
    ("오류코드·인증 문서", ["F07", "F30"]),
    ("국내 시세", ["F04", "F05", "F03", "F16", "F28"]),
    ("SDK·WebSocket 문서", ["F14", "F09"]),
]
SUBMIT = [f for f in F if f["submit"]]
OTHERS = [f for f in F if not f["submit"]]
TOP5 = ["F24", "F08", "F32", "F36", "F16"]

out = []
w = out.append
w("# NH선물 REST API 오류 제보 정리 (team-10, 2026-11-06)")
w("")
w("> 대상: 모의(DEMO) 서버 `apidemo.futures.co.kr`, 개발자센터 명세 49개 API, 공식 Java SDK v1.0.0. 모든 실측은 승인된 읽기 전용 조회와 모의주문 10건(잔고 0 확인)으로 수행했고 실계좌 호출은 없습니다. 계좌번호·키·토큰은 전부 마스킹했습니다.")
w("")
w("## 요약")
w("")
w("| 구분 | 건수 |")
w("| --- | --- |")
w(f"| 후보 총계 | {len(F)} |")
w(f"| 확인된 독립 오류 (CONFIRMED) | **{sum(1 for f in F if f['status'].startswith('CONFIRMED'))}** |")
w(f"| 제출 추천 | **{len(SUBMIT)}** |")
w(f"| 서버 버그 의심 / 정책 확인 / 미재현 | {sum(1 for f in F if f['status']=='SUSPECTED_SERVER_BUG')} / {sum(1 for f in F if f['status']=='NEEDS_POLICY_CLARIFICATION')} / {sum(1 for f in F if f['status']=='NOT_REPRODUCED')} |")
w(f"| 기존 제보 중복(제외) | {sum(1 for f in F if f['status']=='DUPLICATE')} |")
w("")
w("### 제보 가치 상위 5")
w("")
w("| 순위 | ID | 한 줄 요약 | 근거 |")
w("| --- | --- | --- | --- |")
for i, fid in enumerate(TOP5, 1):
    f = BY[fid]
    w(f"| {i} | {fid} | {f['summary']} | {f['verification']} |")
w("")
w("### 제출 전 체크")
w("")
w("- [ ] 팀 오류-문의 채널 최신 글과 중복 대조 (기존 제보 15건과는 대조 완료 → `duplicate_index.json`)")
w("- [ ] 제보 양식에 맞춰 `reports/submission_drafts.md` 의 항목 복사")
w("- [ ] 증거 파일 첨부 (`evidence/` 하위 경로는 각 항목에 기재)")
w("")
w("---")
w("")
w("## 제출 추천 오류 상세")
w("")
w("각 항목: 무엇이 문제인지 → 명세는 뭐라고 하는지 → 실제로 어떻게 나오는지 → 재현 방법 → 영향 → 제안 순서입니다.")
w("")
n = 0
for gname, ids in GROUPS:
    w(f"### {gname}")
    w("")
    for fid in ids:
        f = BY[fid]
        if not f["submit"]:
            continue
        n += 1
        w(f"#### {n}. [{fid}] {f['summary']}")
        w("")
        w(f"- **상태**: {STATUS_KO[f['status']]} · **심각도**: {SEV_KO.get(f['severity'], f['severity'])} · **재현**: {f['reproductions']}회 · **최초 관측**: {f['first_seen'] or '-'}")
        w(f"- **API**: {f['api']}")
        w("- **문서**: " + " · ".join(f"[{i+1}]({u})" for i, u in enumerate(f["urls"])))
        w(f"- **명세 원문**: {f['spec_text']}")
        w(f"- **요청**: `{f['request']}`" if f.get("request") else "- **요청**: -")
        w(f"- **기대 동작**: {f['expected']}")
        w(f"- **실제 응답**: {f['actual']}")
        if f.get("http_status") or f.get("error_code"):
            w(f"- **HTTP/오류코드**: {f.get('http_status') or '-'} / {f.get('error_code') or '-'}")
        w(f"- **사용자 영향**: {f['impact']}")
        w(f"- **수정 제안**: {f['fix']}")
        w(f"- **원인**: {f['root_cause']}")
        if f.get("related_known"):
            w(f"- **기존 제보 관련**: {', '.join(f['related_known'])} (원인은 다름, 채널 재확인 권장)")
        if f.get("live_evidence"):
            w(f"- **실측 보강**: {f['live_evidence']}")
        if f.get("verification_live"):
            w(f"- **실측 보강**: {f['verification_live']}")
        w("- **증거**: " + ", ".join(f"`{e}`" for e in f["evidence"]))
        w("")
w("---")
w("")
w("## 제출 보류 항목 (의심·정책 확인·중복)")
w("")
w("| ID | 상태 | 요약 | 비고 |")
w("| --- | --- | --- | --- |")
for f in OTHERS:
    note = f"중복: {f['duplicate_of']}" if f["duplicate_of"] else (f.get("verification") or "")
    w(f"| {f['id']} | {STATUS_KO[f['status']]} | {f['summary']} | {note} |")
w("")
w("---")
w("")
w("## 검증 방법 요약")
w("")
w("1. **정적 감사**: 개발자센터 명세 JSON 49개·백엔드 IO 포맷·오류코드 표·SDK jar 바이트코드를 자동 비교 (`tools/static_checks.py`, `sdk_vs_web.py`, `errcodes.py`).")
w("2. **저장 로그 재생**: 팀 week02/week03 DEMO 응답 25,000행+ 및 제3자 캡처 152건을 명세와 대조 (`corpus_vs_spec.py`, `replay_checks.py`).")
w("3. **읽기 전용 실측**: 2026-11-05 23:14 KST 33회, 2026-11-06 09:16 KST 54회 + WebSocket 2세션 (`live_readonly_tests.py`, `live_readonly_round2.py`).")
w("4. **모의주문**: 2026-11-06 09:36~09:53 KST 10건 — 해외 MCL 시장가 왕복, 국내 10KTB 지정가→정정→취소, 해외 MCL 지정가→정정→취소→STOP-M→취소. 모두 잔고 0·미체결 0 확인 (`paper_orders.py`, `paper_orders_ovs.py`, 재실행 금지).")
w("")
w("상세 매트릭스: `test_matrix.csv` · 명세 추출: `spec_contracts.json` · 자료 해시: `evidence/doc_inventory.json`")
(A / "reports" / "NOTION_ERROR_REPORT.md").write_text("\n".join(out), encoding="utf-8")
print("notion report:", n, "submitted findings,", len(OTHERS), "others")
