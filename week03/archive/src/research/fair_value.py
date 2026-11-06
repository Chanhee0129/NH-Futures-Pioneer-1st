"""Training-only optional political sensitivity model; insufficient identification is explicit."""
import numpy as np
from ..common import stamp, iso, digest

NOT_ESTIMABLE = "FAIR_VALUE_NOT_ESTIMABLE"


def fit_fair_value(rows, cutoff, config, *, horizon_minutes=15):
    p=config["research_peco"]
    train=[r for r in rows if r["horizon_minutes"]==horizon_minutes and
           stamp(r["label_available_at"]) < stamp(cutoff)]
    reason=None
    if len(train)<p["minimum_rows"]:
        reason="insufficient_training_rows"
    elif len({r["event_id"] for r in train})<p["minimum_independent_events"]:
        reason="insufficient_independent_events"
    elif any(r["data_kind"]=="SYNTHETIC" or r.get("availability_verified") is not True for r in train):
        reason="real_historical_availability_required"
    if reason:
        return {"status":NOT_ESTIMABLE,"reason":reason,"training_rows":len(train)}
    x=np.array([[1,r["shock_S"],r["shock_H"]] for r in train],dtype=float)
    y=np.array([r["forward_return"] for r in train],dtype=float)
    if not np.isfinite(x).all() or not np.isfinite(y).all() or np.linalg.matrix_rank(x)<3 or np.linalg.cond(x)>1e6:
        return {"status":NOT_ESTIMABLE,"reason":"collinear_or_invalid_design"}
    beta=np.linalg.lstsq(x,y,rcond=None)[0]
    return {"status":"ESTIMATED_TRAIN_ONLY","beta":beta.tolist(),"train_cutoff":iso(cutoff),
            "last_label_available_at":max(r["label_available_at"] for r in train),
            "training_hash":digest(train),"training_event_ids":sorted({r["event_id"] for r in train}),
            "horizon_minutes":horizon_minutes,"training_rows":len(train),
            "performance":"NOT_EVALUATED_OOS"}


def expected_return(model, senate, house, at):
    if model.get("status")!="ESTIMATED_TRAIN_ONLY" or stamp(at)<=stamp(model["train_cutoff"]) or house is None:
        raise ValueError("fair_value_unavailable_or_training_leakage")
    b=model["beta"]
    return b[0]+b[1]*senate["shock"]+b[2]*house["shock"]


def fair_price(model, senate, house, at, current_price, roundtrip_usd=4, risk_buffer_usd=0):
    mu=expected_return(model,senate,house,at)
    if current_price<=0:
        raise ValueError("invalid_reference_price")
    edge=current_price*100*mu
    return {"expected_return":mu,"conditional_reference_price":current_price*(1+mu),
            "expected_gross_usd":edge,"return_hurdle":(roundtrip_usd+risk_buffer_usd)/(100*current_price),
            "cost_exceeding_direction":1 if edge>roundtrip_usd+risk_buffer_usd else -1 if edge<-(roundtrip_usd+risk_buffer_usd) else 0,
            "interpretation":"Conditional regression estimate, not an observed fair price."}
