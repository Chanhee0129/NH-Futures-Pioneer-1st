"""커밋된 week06 특징·모델이 2026-11-19 실제 DEMO SIGNAL을 그대로 재현하는지 확인한다(오프라인, NH 호출 없음).

runtime_manifest.json의 runtime_features_sha256을 커밋된 features.py로 갱신한 근거를 재현한다.
저장소 루트에서: python -X utf8 week06/analysis/feature_parity_check.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from week06.trading.model import FrozenModel  # noqa: E402

SIGNALS = ROOT / "week05/results/trading/MGCZ26/20261119/runtime.jsonl"
BARS = ROOT / "week05/data/bars_5min/nh_live/MGCZ26.csv"
OUT = ROOT / "week06/results/explorer/feature_parity_20261119.json"


def main():
    model = FrozenModel(ROOT / "week06")
    bars = pd.read_csv(BARS)
    bars["start_utc"] = pd.to_datetime(bars["start_utc"], utc=True)
    signals = [json.loads(line) for line in SIGNALS.read_text(encoding="utf-8").splitlines() if '"SIGNAL"' in line]
    signals = [s for s in signals if s.get("status") == "SIGNAL"]
    rows, worst_prob, worst_feature = [], 0.0, 0.0
    for logged in signals:
        out = model.predict(bars, pd.Timestamp(logged["generated_at"]).to_pydatetime())
        prob = abs(out["probability_up"] - logged["probability_up"])
        feature = max(abs(out["features"][k] - logged["features"][k]) for k in logged["features"])
        worst_prob, worst_feature = max(worst_prob, prob), max(worst_feature, feature)
        rows.append({"decision_at": logged["decision_at"], "logged_side": logged["side"], "side": out["side"],
                     "same_decision_at": out["decision_at"] == logged["decision_at"], "prob_diff": prob,
                     "max_feature_diff": feature})
    result = {"signals": len(rows), "same_side": sum(r["side"] == r["logged_side"] for r in rows),
              "same_decision_at": sum(r["same_decision_at"] for r in rows),
              "max_abs_probability_diff": worst_prob, "max_abs_feature_diff": worst_feature,
              "features_py_sha256": hashlib.sha256((ROOT / "week06/trading/features.py").read_bytes()).hexdigest(),
              "model_sha256": model.model_hash, "signals_source": SIGNALS.relative_to(ROOT).as_posix(),
              "bars_source": BARS.relative_to(ROOT).as_posix(), "rows": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False, indent=2))
    return 0 if result["same_side"] == result["signals"] and worst_prob == 0 and worst_feature == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
