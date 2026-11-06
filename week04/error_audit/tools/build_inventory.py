"""Build the official-document inventory (URL, local copy, SHA256, size, fetch time).

Usage: python -X utf8 -I build_inventory.py <scratch_root> <out_json>
The scratch root holds the raw downloads made during the audit session.
"""
import datetime
import glob
import hashlib
import json
import os
import pathlib
import sys

S = pathlib.Path(sys.argv[1])
OUT = sys.argv[2]


def sha(p):
    h = hashlib.sha256()
    h.update(open(p, "rb").read())
    return h.hexdigest()


NOW = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="seconds")
inv = []


def add(kind, url, path, note=""):
    p = pathlib.Path(path)
    if not p.exists():
        inv.append({"kind": kind, "url": url, "local": None, "sha256": None, "bytes": None, "fetched_at": NOW, "note": note + " (NOT SAVED)"})
        return
    inv.append({"kind": kind, "url": url, "local": p.relative_to(S).as_posix(), "sha256": sha(p), "bytes": p.stat().st_size, "fetched_at": NOW, "note": note})


sdk = S / "sdk" / "Rest-Api-SDK"
for f in ["README.md", "docs/API.md", "docs/ERROR_CODES.md", "lib/nh-futures-sdk.jar", "build.gradle",
          "src/main/java/org/example/STEP1_GetTokenMain.java", "src/main/java/org/example/STEP2_OpenInterestMain.java",
          "src/main/java/org/example/STEP2_OrderMain.java", "src/main/java/org/example/STEP3_SocketAccessKeyMain.java",
          "src/main/java/org/example/STEP4_SocketConnectSubscribeMain.java"]:
    add("official_sdk", "https://github.com/NHFutures/Rest-Api-SDK/blob/main/" + f, sdk / f,
        "git clone main @ f6671427a4a9c892d1cc9eec596d0c42e6b69df6 (2026-09-15 11:20 KST)")
add("official_devcenter", "https://apidev.futures.co.kr/dev-center-api/api/guide/menu", S / "apidev/api_guide_menu.json", "API 목록(그룹 9, API 49)")
add("official_devcenter", "https://apidev.futures.co.kr/dev-center-api/api/guide/policy-limits", S / "apidev/api_guide_policy-limits.json", "호출 제한")
add("official_devcenter", "https://apidev.futures.co.kr/dev-center-api/api/guide/excel-all/getExcel", S / "apidev/excel_all_get.bin",
    "'전체 API Excel' 생성 원본 JSON(menuList + documentSpecsList 49). Excel 파일은 브라우저에서 이 JSON으로 생성됨")
for f in sorted(glob.glob(str(S / "apidev/detail_*_*.json"))):
    b = os.path.basename(f)[7:-5]
    aid, t = b.split("_")
    add("official_devcenter_spec", f"https://apidev.futures.co.kr/dev-center-api/api/guide/detail?apiId={aid}&ver=1&apiType={t}", f, "웹 API 명세(요청/응답 필드)")
for f in sorted(glob.glob(str(S / "apidev/ioformat/io_*_*.json"))):
    b = os.path.basename(f)[3:-5]
    aid, t = b.split("_")
    add("official_devcenter_backend_ioformat", f"POST https://apidev.futures.co.kr/dev-center-api/api/guide/ioformat/get body={{apiId:{aid},ver:1,apiType:{t}}}", f,
        "Excel 다운로드 버튼이 호출하는 백엔드 IO 포맷(비공개 필드 포함)")
add("official_devcenter", "https://apidev.futures.co.kr/#/api/info/error-code (data embedded in js/2019.622535ed.js)", S / "apidev/error_codes_web.json",
    "오류 코드 페이지 표(141행). '오류 코드 정의서 다운로드'는 이 배열로 브라우저에서 Excel 생성")
add("official_devcenter", "POST https://apidev.futures.co.kr/dev-center-api/archive/detail (FAQ 13, 공지 5, 자료실 1)", S / "apidev/faq/details.json")
for f in sorted(glob.glob(str(S / "apidev/master/*.mst.gz"))):
    add("official_master", "https://apidev.futures.co.kr/guide/master/" + os.path.basename(f), f, "종목 마스터")
for c, n in [("1020200", "해외선물 거래가이드"), ("1050400", "모의거래 안내"), ("1010200", "국내선물 거래가이드"), ("3000046", "약관 및 위험고지 목록"), ("3000017", "해외 증거금안내(표는 스크립트 로딩, 수치 미확보)")]:
    add("official_homepage", f"https://futures.co.kr/content/Getcontent.do?content={c}", S / f"futuresco/content_{c}.html", n)
add("official_homepage", "https://futures.co.kr/cmm/fms/FileDownBefore.do?bbsId=BBSMSTR_000000000282&bbsType=PD07", S / "futuresco/PD07_overseas_risk_disclosure.pdf", "해외파생상품 위험고지서 PDF 4p")
add("thirdparty_reference", "https://github.com/PetterChanHyuk/nh-futures-open-api (local copy nh-futures-open-api-main)", S / "none", "비공식 참고 구현 + 2026-09 실제 응답 캡처 152건 (출처 구분: 사용자/제3자)")
json.dump(inv, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(inv), "artifacts ->", OUT)
