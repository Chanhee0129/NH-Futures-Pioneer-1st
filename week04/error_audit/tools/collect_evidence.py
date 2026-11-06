"""Copy sanitised evidence into week04/error_audit/evidence.

Sanitisation: account numbers, account names, order IDs (user id), IP addresses,
tokens, app keys are masked before anything is written into the repository.

Usage: python -X utf8 -I collect_evidence.py <scratch_root> <repo_root> <evidence_dir>
"""
import json
import pathlib
import re
import shutil
import sys

S, R, E = (pathlib.Path(a) for a in sys.argv[1:4])
E.mkdir(parents=True, exist_ok=True)

MASK_KEYS = {"occurs1_ac_no", "occurs1_ac_nm", "ac_no", "ac_nm", "occurs1_ord_id", "occurs1_user_ip_addr", "occurs1_ip_addr", "occurs1_user_id",
             "access_token", "access_key", "appkey", "appsecret", "sandboxAccessToken", "occurs1_mac_addr", "occurs1_cust_nm", "ntMngrId", "ntWriter"}
IP_RE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


def sanitise(o):
    if isinstance(o, dict):
        return {k: ("***MASKED***" if k in MASK_KEYS and o[k] not in (None, "") else sanitise(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [sanitise(x) for x in o]
    if isinstance(o, str):
        return IP_RE.sub("***.***.***.***", o)
    return o


def dump(obj, name):
    json.dump(sanitise(obj), open(E / name, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("wrote", name)


# 1 official spec contracts + static checks + ioformat diff + corpus comparison
for src, name in [("out/spec_contracts.json", "spec_contracts.json"), ("out/static_checks.json", "static_checks.json"), ("out/ioformat_diff.json", "ioformat_vs_public_spec.json"),
                  ("out/corpus_vs_spec.json", "corpus_vs_spec.json"), ("apidev/error_codes_web.json", "error_codes_web_devcenter.json"), ("apidev/faq/details.json", "devcenter_faq_notice_details.json"),
                  ("apidev/api_guide_policy-limits.json", "devcenter_policy_limits.json"), ("apidev/api_guide_menu.json", "devcenter_api_menu.json")]:
    dump(json.load(open(S / src, encoding="utf-8")), name)
# 2 selected raw spec details (cited APIs) with sandbox token stripped
for aid in (216, 221, 223, 234, 236, 237, 241, 242, 244, 263, 264, 265, 267, 270, 271, 273, 274, 275, 276, 277, 207, 190, 191, 180, 8, 80):
    for t in ("H", "W"):
        p = S / f"apidev/detail_{aid}_{t}.json"
        if p.exists():
            d = json.load(open(p, encoding="utf-8"))
            d.pop("sandboxAccessToken", None)
            dump(d, f"spec_detail_{aid}_{t}.json")
    p = S / f"apidev/ioformat/io_{aid}_H.json"
    if p.exists():
        dump(json.load(open(p, encoding="utf-8")), f"ioformat_{aid}_H.json")
# 3 response corpus (sanitised, lists trimmed to 3 rows)
corpus = json.load(open(S / "out/response_corpus.json", encoding="utf-8"))


def trim(o):
    if isinstance(o, dict):
        return {k: trim(v) for k, v in o.items()}
    if isinstance(o, list):
        return [trim(x) for x in o[:3]] + ([f"...{len(o)-3} more rows omitted"] if len(o) > 3 else [])
    return o


dump([dict(rec, response=trim(rec["response"])) for rec in corpus], "response_corpus_sanitised.json")
# 4 SDK jar structural evidence
shutil.copy(S / "sdk_body_fields.txt", E / "sdk_jar_input_models.txt")
shutil.copy(S / "fixture_shapes.txt", E / "thirdparty_fixture_shapes.txt")
# 5 journal-derived statistics (recomputed here for reproducibility)
print("done")
