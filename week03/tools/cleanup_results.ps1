param([switch]$Preview)

$ErrorActionPreference = 'Stop'
$weekRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$cleanupRoot = (Resolve-Path -LiteralPath (Join-Path $weekRoot 'results')).Path

$preserveNames = @(
    'single_run_20261103_125907_ac4e68',
    'new_run_20261104_091326_c18107',
    'new_run_20261104_101414_11ef9d',
    'llm_replay_20261104_102052_d0d508',
    'demo_roundtrip_20261102'
)
$removeDirectories = @(
    'b3_integration_20261102',
    'b4_local_20261102',
    'b4_observation_20261102',
    'bluesky_probe_20261103',
    'commodity_oil_20261102',
    'election_shadow_20261102',
    'final_replay',
    'llm_replay_20261104_101836_367e97',
    'llm_shadow_20261103',
    'month_collection_20261102',
    'new_check_20261104_090911_80c556',
    'new_llm_test_20261104_090844_67f6e3',
    'new_llm_test_20261104_091018_77fcd1',
    'new_sources_20261104_085739_abdb3f',
    'new_sources_20261104_090752_909123',
    'peco_20261102',
    'peco_discovery_20261102',
    'peco_gate_20261103',
    'peco_llm_20261103',
    'peco_llm_screening_20261103',
    'peco_preflight_20261102',
    'peco_readiness_20261103_2240',
    'peco_semantic_20261103',
    'peco_validation_20261102',
    'qwen_direction_20261104_012317',
    'review_dataset_20261102',
    'single_check_20261103_094731_a0248c',
    'single_check_20261103_095043_ef4b2c',
    'single_check_20261103_102645_3d7e35',
    'single_run_20261103_101036_107d36',
    'single_run_20261103_101717_b3e41d',
    'single_run_20261103_102658_bcf327'
)
$removeFiles = @(
    'legacy_regression_notes.json',
    'local_reference_hashes.json',
    'nh_api_matrix.json',
    'nh_master_evidence.json',
    'parameter_freeze.json',
    'public_api_audit.json',
    'tests_junit.xml',
    'tests_report.json'
)

foreach ($name in $preserveNames) {
    if (-not (Test-Path -LiteralPath (Join-Path $cleanupRoot $name) -PathType Container)) {
        throw "Missing preserved directory: $name"
    }
}

# Validate every absolute target before deleting anything.
$targets = @(
    foreach ($name in @($removeDirectories + $removeFiles)) {
        if ($preserveNames -contains $name) { throw "Preserved name in removal list: $name" }
        $path = Join-Path $cleanupRoot $name
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $resolved = (Resolve-Path -LiteralPath $path).Path
        if (-not $resolved.StartsWith($cleanupRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or
            [IO.Path]::GetDirectoryName($resolved) -ne $cleanupRoot) {
            throw "Removal target is outside results: $resolved"
        }
        $item = Get-Item -LiteralPath $resolved -Force
        if (($removeDirectories -contains $name) -ne $item.PSIsContainer) {
            throw "Unexpected target type: $resolved"
        }
        $entries = @($item)
        if ($item.PSIsContainer) { $entries += @(Get-ChildItem -LiteralPath $resolved -Recurse -Force) }
        if (@($entries | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count -gt 0) {
            throw "Reparse point in removal target: $resolved"
        }
        $files = @($entries | Where-Object { -not $_.PSIsContainer })
        [pscustomobject]@{
            Path = $resolved
            Files = $files.Count
            Bytes = ($files | Measure-Object -Property Length -Sum).Sum
        }
    }
)

if ($Preview) {
    $targets | Format-Table Path, Files, Bytes -AutoSize
    Write-Output ('Preview only. Targets: {0}; files: {1}' -f $targets.Count, ($targets | Measure-Object -Property Files -Sum).Sum)
    return
}

$preservedHashes = @(
    foreach ($name in $preserveNames) {
        foreach ($file in Get-ChildItem -LiteralPath (Join-Path $cleanupRoot $name) -Recurse -File -Force) {
            Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256
        }
    }
    Get-FileHash -LiteralPath (Join-Path $weekRoot 'run.py') -Algorithm SHA256
    Get-FileHash -LiteralPath (Join-Path $weekRoot 'run_new.py') -Algorithm SHA256
)

foreach ($target in $targets) {
    Remove-Item -LiteralPath $target.Path -Recurse -Force -ErrorAction Stop
}

foreach ($record in $preservedHashes) {
    if (-not (Test-Path -LiteralPath $record.Path -PathType Leaf) -or
        (Get-FileHash -LiteralPath $record.Path -Algorithm SHA256).Hash -ne $record.Hash) {
        throw "Preserved file verification failed: $($record.Path)"
    }
}

$removedBytes = ($targets | Measure-Object -Property Bytes -Sum).Sum
Write-Output ('Cleanup complete. Targets: {0}; files: {1}; MiB: {2:N2}' -f $targets.Count, ($targets | Measure-Object -Property Files -Sum).Sum, ($removedBytes / 1MB))
Write-Output ('Preserved files and trading code verified: {0}' -f $preservedHashes.Count)
Get-ChildItem -LiteralPath $cleanupRoot -Directory | Select-Object -ExpandProperty Name
