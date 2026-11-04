"""Measured timestamp differences only; missing/negative values never imputed."""
import math
from statistics import mean, median

from .bluesky_client import timestamp


def seconds_between(later, earlier):
    a, b = timestamp(later), timestamp(earlier)
    return (a-b).total_seconds() if a and b else None


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    x = (len(values)-1)*p
    lo, hi = math.floor(x), math.ceil(x)
    return values[lo] + (values[hi]-values[lo])*(x-lo)


def distribution(values):
    present = [v for v in values if v is not None and math.isfinite(v)]
    valid = [v for v in present if v >= 0]
    result = {"n_total": len(values), "n_valid_nonnegative": len(valid),
              "n_missing": len(values)-len(present), "n_negative": sum(v < 0 for v in present),
              "negative_policy": "retained_in_rows_excluded_from_latency_percentiles",
              "small_sample": len(valid) < 100, "units": "seconds"}
    result.update(mean=mean(valid) if valid else None, median=median(valid) if valid else None,
                  p90=percentile(valid, .90), p95=percentile(valid, .95),
                  p99=percentile(valid, .99), maximum=max(valid) if valid else None)
    for limit in (5, 30, 60):
        result[f"within_{limit}s_fraction"] = sum(v <= limit for v in valid)/len(valid) if valid else None
    return result


def summarize(rows):
    live = [r for r in rows if not r["backlog_or_preconnection"]]
    return {"posts": len(rows), "live_posts": len(live),
            "trusted_posts": sum(r["trusted"] for r in rows),
            "keyword_matched_posts": sum(r["relevance"] != "IRRELEVANT" for r in rows),
            "trusted_relevant_posts": sum(r["trusted"] and r["relevance"] != "IRRELEVANT" for r in rows),
            "posts_with_links": sum(r["link_count"] > 0 for r in rows),
            "post_to_local_all": distribution([r["post_latency_seconds"] for r in rows]),
            "post_to_local_live": distribution([r["post_latency_seconds"] for r in live]),
            "jetstream_to_local_live": distribution([r["jetstream_latency_seconds"] for r in live]),
            "clock_warning": "Neither client-createdAt nor server time proves political-event time; no clock correction applied"}
