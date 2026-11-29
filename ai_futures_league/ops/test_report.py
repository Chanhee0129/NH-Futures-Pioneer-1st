"""Run the pytest suite and record a summary in reports/test_results.json (shown on the System page).

    python -m ai_futures_league.ops.test_report
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from ..settings import REPO, REPORTS, iso, write_json


def main() -> int:
    xml = Path(tempfile.mkdtemp()) / "junit.xml"
    r = subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "ai_futures_league/tests", "-q", "-p", "no:cacheprovider",
                        f"--junitxml={xml}"], cwd=REPO, capture_output=True, text=True)
    root = ET.parse(xml).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    cases = []
    for tc in suite.iter("testcase"):
        status = "failed" if tc.find("failure") is not None or tc.find("error") is not None else (
            "skipped" if tc.find("skipped") is not None else "passed")
        cases.append({"name": f"{tc.get('classname')}::{tc.get('name')}", "status": status, "time_s": float(tc.get("time") or 0)})
    out = {"at": iso(), "passed": sum(c["status"] == "passed" for c in cases),
           "failed": sum(c["status"] == "failed" for c in cases), "skipped": sum(c["status"] == "skipped" for c in cases),
           "duration_s": round(float(suite.get("time") or 0), 2), "exit_code": r.returncode,
           "note": "Mock/Stub only: no NH order is sent by any test; NH read-only results are in reports/nh_checks/.",
           "cases": cases}
    write_json(REPORTS / "test_results.json", out)
    print(r.stdout[-600:])
    print({k: out[k] for k in ("passed", "failed", "skipped", "duration_s")})
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
