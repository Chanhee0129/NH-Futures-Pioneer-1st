"""Run the actual offline test suite and persist its exit code and counts."""
import json
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from .src.common import ROOT, git_info, code_hash, write_json

def main():
    results=ROOT/"results"
    results.mkdir(exist_ok=True)
    xml=results/"tests_junit.xml"
    command=[sys.executable,"-m","pytest","week03/tests","-q","--junitxml",str(xml)]
    started=datetime.now(timezone.utc).isoformat()
    run=subprocess.run(command,cwd=ROOT.parent,text=True,encoding="utf-8",errors="replace",
                       capture_output=True)
    suites=ET.parse(xml).getroot().findall("testsuite") if xml.exists() else []
    counts={k:sum(int(s.get(k,0)) for s in suites) for k in ("tests","failures","errors","skipped")}
    counts["passed"]=counts["tests"]-counts["failures"]-counts["errors"]-counts["skipped"]
    report={"started_at":started,"finished_at":datetime.now(timezone.utc).isoformat(),
        "python":platform.python_version(),"command":"python -m pytest week03/tests -q --junitxml week03/results/tests_junit.xml",
        "returncode":run.returncode,"counts":counts,"scope":"week03 offline tests only",
        "verification":"ACTUALLY_EXECUTED","data_kind":"SYNTHETIC_TESTS_NOT_TRADING_RESULTS",
        **git_info(),"code_sha256":code_hash(),"stdout":run.stdout,"stderr":run.stderr}
    write_json(results/"tests_report.json",report)
    print(run.stdout)
    if run.stderr:
        print(run.stderr,file=sys.stderr)
    return run.returncode

if __name__=="__main__":
    raise SystemExit(main())
