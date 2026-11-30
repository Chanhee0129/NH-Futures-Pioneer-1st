#!/usr/bin/env bash
# Waits for the news collectors to exit, then runs the full pre-registered pipeline end to end.
cd "$(dirname "$0")/../.."
R=event_to_alpha/run.sh
while powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { \$_.CommandLine -like '*gdelt_g*' }) { exit 0 } else { exit 1 }"; do
  sleep 30
done
echo "collectors done $(date)"
$R -m event_to_alpha.events.build > event_to_alpha/data_local/build_final.out 2>&1 && echo "build ok $(date)"
$R -m event_to_alpha.events.evaluate event_to_alpha/data_local/llm/reference_annotation_pilot.json > event_to_alpha/data_local/evaluate_final.out 2>&1 && echo "evaluate ok"
$R -m event_to_alpha.research.run_all > event_to_alpha/data_local/run_all_final.out 2>&1 && echo "run_all ok $(date)"
$R -m event_to_alpha.reports.data_docs > /dev/null 2>&1 && echo "data_docs ok"
$R -m event_to_alpha.reports.final_docs && echo "final_docs ok $(date)"
