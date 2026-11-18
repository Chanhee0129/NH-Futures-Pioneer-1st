"""분봉 수집 전에 MGC 인접 월물의 일별 거래량을 점검한다."""
import argparse
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path
import sys

from collect import Client, CollectionError, UTC, api_key

ROOT = Path(__file__).resolve().parents[1]


def weekday_start(end, count):
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return days[-1]


def main():
    parser = argparse.ArgumentParser(description="MGC 월물별 일별 거래량 점검")
    parser.add_argument("--date", type=date.fromisoformat, required=True, help="마지막 CME 거래일")
    parser.add_argument("--sessions", type=int, default=20)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    try:
        if not 2 <= args.sessions <= 120:
            raise CollectionError("점검 일수는 2~120일로 지정하세요.")
        if args.date.weekday() >= 5:
            raise CollectionError("마지막 거래일은 평일로 지정하세요.")
        if datetime.combine(args.date, datetime.min.time(), UTC) > datetime.now(UTC) - timedelta(days=1):
            raise CollectionError("종료된 과거 CME 거래일을 지정하세요.")
        start = weekday_start(args.date, args.sessions)
        destination = ROOT / "data" / "reference" / f"contract_check_{args.date}_{args.sessions}sessions.json"
        if destination.exists() and not args.refresh:
            document = json.loads(destination.read_text(encoding="utf-8"))
            print(json.dumps(document["summary"], ensure_ascii=False, indent=2))
            return 0
        client = Client(api_key())
        contract_pages = client.pages("/futures/v1/contracts", {
            "date": start.isoformat(), "product_code": "MGC", "active": "true",
            "type": "single", "limit": 1000})
        contracts = {r["ticker"]: r for p in contract_pages for r in p["results"]
                     if r.get("product_code") == "MGC" and r.get("active")}
        candidates = sorted(contracts.values(), key=lambda r: (r["last_trade_date"], r["ticker"]))[:3]
        if len(candidates) != 3:
            raise CollectionError("비교할 인접 3개 월물 정보를 확인하지 못했습니다.")
        volumes, raw_pages = {}, {}
        for contract in candidates:
            ticker = contract["ticker"]
            pages = client.pages("/futures/v1/aggs/" + ticker, {
                "resolution": "1session", "window_start.gte": (start - timedelta(days=1)).isoformat(),
                "window_start.lt": args.date.isoformat(), "sort": "window_start.asc", "limit": 50000})
            raw_pages[ticker] = pages
            daily = {}
            for page in pages:
                for row in page["results"]:
                    day = date.fromisoformat(str(row["session_end_date"])[:10])
                    if not start <= day <= args.date:
                        continue
                    volume = float(row["volume"])
                    if not math.isfinite(volume) or volume < 0 or not volume.is_integer() or day.isoformat() in daily:
                        raise CollectionError("일별 거래량 또는 세션 날짜 검증에 실패했습니다.")
                    daily[day.isoformat()] = int(volume)
            volumes[ticker] = daily
        reference = "MGCZ6" if "MGCZ6" in volumes else candidates[1]["ticker"]
        dates = sorted(volumes[reference])
        rows, win_days, shares = [], {c["ticker"]: 0 for c in candidates}, []
        for day in dates:
            per_contract = {ticker: daily.get(day, 0) for ticker, daily in volumes.items()}
            total = sum(per_contract.values())
            winners = [ticker for ticker, volume in per_contract.items() if volume == max(per_contract.values())]
            for ticker in winners:
                win_days[ticker] += 1
            share = per_contract[reference] / total if total else None
            if share is not None:
                shares.append(share)
            rows.append(dict(session_end_date=day, volume_contracts=per_contract,
                             highest_volume_contracts=winners, reference_share=share))
        summary = dict(start_session_date=start.isoformat(), end_session_date=args.date.isoformat(),
                       requested_weekdays=args.sessions, observed_reference_sessions=len(dates),
                       date_basis="CME_SESSION_END_DATE_NOT_KST_CALENDAR_DAY",
                       compared_contracts=[dict(ticker=c["ticker"], last_trade_date=c["last_trade_date"],
                                               total_volume=sum(volumes[c["ticker"]].values()),
                                               highest_volume_sessions=win_days[c["ticker"]]) for c in candidates],
                       reference_contract=reference,
                       minimum_reference_share=min(shares) if shares else None,
                       reference_leads_every_observed_session=bool(dates) and win_days[reference] == len(dates),
                       all_requested_weekdays_observed=len(dates) == args.sessions,
                       scope_note="시작일에 거래 가능했던 인접 3개 월물만 비교. 전체 월물 비교는 아님.",
                       missing_bar_note="성공한 전체 페이지 조회에서 봉이 없는 날짜는 비교 거래량 0으로 표시.",
                       requests_sent=len(client.requests), checked_at_utc=datetime.now(UTC).isoformat())
        document = dict(summary=summary, daily_comparison=rows, contracts=candidates,
                        requests=client.requests, contract_pages=contract_pages, aggregate_pages=raw_pages)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".json.tmp")
        try:
            temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"점검 결과: {destination}")
        return 0
    except (CollectionError, OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, CollectionError) else type(exc).__name__
        print(f"점검 중단: {message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
