$ErrorActionPreference = 'Stop'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'

python -B -X utf8 -m week05.results.gbp48_recovery.audit
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python -B -X utf8 -m week05.results.gbp48_recovery.experiment
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python -B -X utf8 -m week05.results.gbp48_recovery.check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python -B -X utf8 -m week05.results.gbp48_recovery.report
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
