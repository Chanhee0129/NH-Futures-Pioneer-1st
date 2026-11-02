"""Competing, unverified economic hypotheses. No inference of causal truth."""
HYPOTHESES = {
    "H+": "Political pressure may raise Iran confrontation and oil supply-risk premium.",
    "H-": "Congressional constraint may reduce confrontation and oil supply-risk premium.",
    "H0": "Political probabilities have no incremental predictive information; no entry.",
}


def orientation(hypothesis):
    if hypothesis not in HYPOTHESES:
        raise ValueError("unknown_hypothesis")
    return {"H+": 1, "H-": -1, "H0": 0}[hypothesis]
