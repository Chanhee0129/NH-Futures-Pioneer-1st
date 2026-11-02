"""Read-only preliminary MCL statistics and official Polymarket price history."""
import argparse
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import socket
import statistics
import sys
from urllib import request, parse, error
import uuid

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
TOKEN = "113287701564209339913693347405685749986285999146352375265161592243948562084773"
GAMMA = "https://gamma-api.polymarket.com/markets/562793"
HISTORY = "https://data-api.polymarket.com/v2/prices-history"


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def get(url):
    result = {"url": url, "sent_at": datetime.now(UTC).isoformat()}
    try:
        req = request.Request(url, headers={"Accept": "application/json", "User-Agent": "NH-week03-readonly-analysis/1.0"})
        with request.build_opener(NoRedirect()).open(req, timeout=12) as response:
            result.update(http_status=response.status, status="HTTP_JSON_OK", data=json.load(response))
    except error.HTTPError as exc:
        result.update(http_status=exc.code, status="HTTP_" + str(exc.code))
        try:
            result["error_headers"] = {
                name: exc.headers.get(name)
                for name in ("Content-Type", "Server", "CF-Ray", "Retry-After")
                if exc.headers and exc.headers.get(name)
            }
            body = exc.read(8193)
            result["error_body_truncated"] = len(body) > 8192
            result["error_body"] = body[:8192].decode("utf-8", errors="replace")
            try:
                details = json.loads(result["error_body"])
                if isinstance(details, dict):
                    result["error_details"] = details
            except ValueError:
                pass
        except (OSError, ValueError) as body_error:
            result["error_body_read_failure"] = type(body_error).__name__
        finally:
            exc.close()
    except (error.URLError, OSError, TimeoutError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        status = "DNS_FAILURE" if isinstance(reason, socket.gaierror) else type(reason).__name__
        result.update(http_status=None, status=status)
    result["received_at"] = datetime.now(UTC).isoformat()
    return result


def mcl_saved_statistics():
    paths = [ROOT / "week03/results/month_collection_20261102/mcl_bar_capture.jsonl",
             ROOT / "week03/results/peco_20261102/api_readonly/nh_market_reads.json"]
    merged, sources, conflicts = {}, [], []
    for path in paths:
        if not path.exists():
            continue
        if path.suffix == ".jsonl":
            with path.open(encoding="utf-8") as stream:
                record = next((json.loads(line) for line in stream if json.loads(line).get("api") == "chart-minute"), None)
        else:
            record = next((r for r in json.loads(path.read_text(encoding="utf-8")) if r["api"] == "chart-minute"), None)
        if not record:
            continue
        received = utc(record["received_at"])
        sources.append({"path": str(path.relative_to(ROOT)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "received_at": received.isoformat()})
        for row in record["raw"]["Occurs1"]:
            t = datetime.strptime(row["occurs1_ref_dt"] + row["occurs1_exch_tm"], "%Y%m%d%H%M%S").replace(tzinfo=KST)
            if t + timedelta(minutes=1) > received:
                continue
            values = {k: float(row["occurs1_" + k + "_pric"]) for k in ("open", "high", "low", "close")}
            if not all(math.isfinite(v) for v in values.values()) or not values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
                raise ValueError("invalid_saved_ohlc")
            values["reported_quantity"] = int(row["occurs1_cum_trd_qty"])
            if t in merged and merged[t] != values:
                conflicts.append(t.isoformat())
            merged[t] = values
    if not merged:
        return {"status": "NO_SAVED_MCL_DATA"}
    bars = [{"time": t, **v} for t, v in sorted(merged.items())]
    rows = []
    for minutes in (5, 15, 30, 60):
        changes, ranges, excursions = [], [], []
        for i in range(0, len(bars) - minutes + 1, minutes):
            part = bars[i:i + minutes]
            if (part[-1]["time"] - part[0]["time"]).total_seconds() != (minutes - 1) * 60:
                continue
            opening = part[0]["open"]
            high, low = max(x["high"] for x in part), min(x["low"] for x in part)
            changes.append(abs(part[-1]["close"] - opening))
            ranges.append(high - low)
            excursions.append(max(high - opening, opening - low))
        if changes:
            rows.append({"minutes": minutes, "nonoverlapping_blocks": len(changes),
                         "mean_abs_open_close_usd_per_barrel": round(statistics.mean(changes), 5),
                         "median_abs_open_close_usd_per_barrel": round(statistics.median(changes), 5),
                         "mean_high_low_range_usd_per_barrel": round(statistics.mean(ranges), 5),
                         "median_high_low_range_usd_per_barrel": round(statistics.median(ranges), 5),
                         "p90_max_abs_excursion_usd_per_barrel": round(sorted(excursions)[math.ceil(.9 * len(excursions)) - 1], 5)})
    hourly = []
    for hour in sorted({r["time"].strftime("%Y-%m-%d %H:00") for r in bars}):
        part = [r for r in bars if r["time"].strftime("%Y-%m-%d %H:00") == hour]
        hourly.append({"hour_kst": hour, "minutes_observed": len(part),
                       "reported_quantity_sum_semantics_unverified": sum(r["reported_quantity"] for r in part)})
    return {"status": "PRELIMINARY_SAVED_NH_DEMO_RESPONSE_ONLY", "sources": sources,
            "first_bar_kst": bars[0]["time"].isoformat(), "last_bar_kst": bars[-1]["time"].isoformat(),
            "closed_bars_under_assumption": len(bars), "overlap_conflicts": conflicts,
            "gaps": sum((b["time"] - a["time"]).total_seconds() != 60 for a, b in zip(bars, bars[1:])),
            "horizons": rows, "hourly_reported_quantities": hourly,
            "limitations": ["Assumes raw dates/times label KST bar starts; final bar-clock verification is incomplete.",
                            "One partial trading day, not a multi-day average or an evening-session estimate.",
                            "Reported quantity field is not independently verified as per-minute volume.",
                            "High-low range and absolute movement are not achievable or expected trading profit."]}


def probability_statistics(rows, requested_start, requested_end, bucket):
    points = {}
    invalid = 0
    for row in rows:
        try:
            t, p = float(row["timestamp"]), float(row["price"])
            if not math.isfinite(t) or not math.isfinite(p) or not requested_start <= t < requested_end or not 0 <= p <= 1:
                raise ValueError()
            points[t] = p
        except (KeyError, ValueError, TypeError):
            invalid += 1
    times = sorted(points)
    daily = []
    for day in sorted({datetime.fromtimestamp(t, KST).date().isoformat() for t in times}):
        part = [t for t in times if datetime.fromtimestamp(t, KST).date().isoformat() == day]
        prices = [points[t] for t in part]
        daily.append({"date_kst": day, "samples": len(part), "first_kst": datetime.fromtimestamp(part[0], KST).isoformat(),
                      "last_kst": datetime.fromtimestamp(part[-1], KST).isoformat(),
                      "observed_min_probability": min(prices), "observed_max_probability": max(prices),
                      "sampled_range_percentage_points": round(100 * (max(prices) - min(prices)), 4)})
    changes = []
    for minutes in (5, 15, 30, 60):
        values = []
        for t in times:
            target = t - minutes * 60
            j = bisect_right(times, target) - 1
            if j >= 0 and 0 <= target - times[j] <= bucket:
                values.append(abs(points[t] - points[times[j]]) * 100)
        if values:
            changes.append({"minutes": minutes, "overlapping_observations_not_independent": len(values),
                            "median_abs_change_percentage_points": round(statistics.median(values), 4),
                            "max_abs_change_percentage_points": round(max(values), 4),
                            "observations_at_least_2pp_not_trade_count": sum(v >= 2 - 1e-9 for v in values)})
    return {"unique_points": len(points), "invalid_points": invalid, "daily": daily, "window_changes": changes,
            "limitations": ["Daily extrema are extrema of returned samples, not a full tick-level high/low.",
                            "First/last days and gaps may have incomplete coverage.",
                            "Official token history is not assumed identical to Gamma display-price timing.",
                            "Price history does not contain hourly trading volume."]}


def main():
    parser = argparse.ArgumentParser(description="과거 확률 접근과 저장된 MCL 변동을 확인합니다. 주문·NH 인증 없음.")
    parser.add_argument("--offline", action="store_true", help="외부 조회 없이 저장된 MCL만 분석")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.days <= 14:
        parser.error("days는 1~14 범위입니다.")
    out = args.output or Path(__file__).parent / "results" / ("conditions_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    out.mkdir(parents=True, exist_ok=False)
    summary = {"created_at_kst": datetime.now(KST).isoformat(), "mcl": mcl_saved_statistics(),
               "polymarket": {"status": "NOT_REQUESTED_OFFLINE"}, "orders": 0}
    if not args.offline:
        metadata = get(GAMMA)
        save(out / "gamma_probe.json", metadata)
        token = TOKEN
        mapping_source = "PREVIOUSLY_RECORDED_MAPPING"
        if metadata.get("data"):
            m = metadata["data"]
            labels = json.loads(m["outcomes"]) if isinstance(m["outcomes"], str) else m["outcomes"]
            raw_ids = m["positionIds" if m.get("version") == "v2" else "clobTokenIds"]
            ids = json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids
            if str(m["id"]) != "562793" or len(labels) != 2 or set(labels) != {"Yes", "No"} or len(ids) != 2:
                raise ValueError("market_identity_or_outcome_mapping_changed")
            token = str(ids[labels.index("Yes")]); mapping_source = "THIS_RUN_GAMMA"
        end = int(datetime.now(UTC).timestamp()); start = end - args.days * 86400
        parameters = {"token_id": token, "start": start, "end": end, "bucket_seconds": 300, "limit": 1000}
        collected, requests, complete, status = [], [], False, "NOT_REQUESTED"
        for page in range(10):
            response = get(HISTORY + "?" + parse.urlencode(parameters))
            save(out / ("history_page_%02d.json" % (page + 1)), response)
            requests.append({k: v for k, v in response.items() if k != "data"})
            status = response["status"]
            if status != "HTTP_JSON_OK":
                break  # no retries after HTTP denial or transport errors
            body = response["data"]
            if not isinstance(body.get("data"), list):
                status = "INVALID_HISTORY_SCHEMA"; break
            collected.extend(body["data"])
            paging = body.get("pagination", {})
            if paging.get("has_more") is False:
                complete = True; break
            cursor = paging.get("next_cursor")
            if not cursor or cursor == parameters.get("cursor"):
                status = "PAGINATION_INCOMPLETE"; break
            parameters["cursor"] = cursor
        summary["polymarket"] = {"status": status, "all_pages_received": complete, "history_data_received": bool(collected),
                                 "mapping_source": mapping_source, "requests": requests,
                                 "analysis": probability_statistics(collected, start, end, 300)}
    save(out / "summary.json", summary)
    mcl = summary["mcl"]
    print("MCL 자료:", mcl.get("first_bar_kst"), "~", mcl.get("last_bar_kst"))
    print("분봉 시각·거래량 의미 미검증, 한 날 일부 구간의 예비 통계입니다.")
    for row in mcl.get("horizons", []):
        print(f"{row['minutes']}분 {row['nonoverlapping_blocks']}구간: 평균 절대변화 {row['mean_abs_open_close_usd_per_barrel']:.4f}, 평균 고저폭 {row['mean_high_low_range_usd_per_barrel']:.4f} 달러/배럴")
    print("폴리마켓 과거 자료:", summary["polymarket"]["status"])
    requests_log = summary["polymarket"].get("requests", [])
    if requests_log:
        details = requests_log[-1].get("error_details", {})
        if details.get("error_name") == "legal_block":
            print("차단 사유: 서버가 법적 사유의 접근 제한(legal_block)을 명시했습니다.")
            print("해당 서비스에 재요청하지 마세요. API 키·요청 간격 변경으로 해결됐다는 근거는 없습니다.")
        if details.get("detail"):
            print("서버 설명:", details["detail"])
    if not args.offline:
        print("과거 유효 표본:", summary["polymarket"]["analysis"]["unique_points"],
              ", 전체 페이지 수신:", summary["polymarket"]["all_pages_received"])
    for row in summary["polymarket"].get("analysis", {}).get("daily", []):
        print(f"{row['date_kst']}: 표본 {row['samples']}개, 관측 고저폭 {row['sampled_range_percentage_points']:.2f}%포인트")
    print("결과:", out.resolve())
    return 0 if args.offline or (complete and summary["polymarket"]["analysis"]["unique_points"] > 0) else 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
