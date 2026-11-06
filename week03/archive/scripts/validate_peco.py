"""Run every repository test with Windows-safe local temp paths, then PECO replay."""
import argparse
from datetime import datetime, timezone
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True,help="New validation directory, never overwritten")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    output=args.output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    temp=root/"week03/runtime"/("validation_"+uuid.uuid4().hex)
    temp.mkdir(parents=True)
    env={**os.environ,"TEMP":str(temp),"TMP":str(temp),"PYTHONIOENCODING":"utf-8"}
    command=[sys.executable,"-m","pytest","-q","week02/tests","week03/tests","week03/test",
             "--basetemp="+str(temp/"pytest"),"--tb=short","--junitxml="+str(output/"junit.xml")]
    tests=subprocess.run(command,cwd=root,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace")
    (output/"pytest.log").write_text(tests.stdout+tests.stderr,encoding="utf-8")
    count=lambda key:int(re.search(r"(\d+) "+key,tests.stdout).group(1)) if re.search(r"(\d+) "+key,tests.stdout) else 0
    report={"command":command,"exit_code":tests.returncode,"pass":count("passed"),
            "fail":count("failed"),"skip":count("skipped"),"subtests_passed":count("subtests passed"),
            "run_at":datetime.now(timezone.utc).isoformat(),"python":sys.version,
            "dependencies":{name:importlib.metadata.version(name) for name in
                            ("pytest","PyYAML","numpy","statsmodels","matplotlib","jsonschema")},
            "temp_policy":"All pytest and tempfile temporary files under ignored week03/runtime"}
    (output/"test_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))
    if tests.returncode:
        print(tests.stdout[-5000:])
        return tests.returncode
    command=[sys.executable,"-m","week03.src.main","political-replay","--synthetic","--mock-llm",
             "--output",str(output/"synthetic_replay")]
    result=subprocess.run(command,cwd=root,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace")
    (output/"replay.log").write_text(result.stdout+result.stderr,encoding="utf-8")
    print("REPLAY exit:",result.returncode)
    return result.returncode


if __name__=="__main__":
    raise SystemExit(main())
