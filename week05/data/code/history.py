"""검증된 기존 자료를 보존하여 MGC 5분봉을 최대 240평일로 확장한다."""
import argparse
import csv
from datetime import date, datetime, time as clock_time, timedelta
import hashlib
import io
import json
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo

from collect import (Client, CollectionError, FIELDS, KST, ROOT, UTC,
                     api_key, nanoseconds, normalize)


def save_json(path, document):
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2,
                                         allow_nan=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def weekdays(last, count):
    found, cursor = [], last
    while len(found) < count:
        if cursor.weekday() < 5:
            found.append(cursor)
        cursor -= timedelta(days=1)
    return sorted(found)


def fetch(client, reference, destination, key, path, params):
    if key in reference["responses"]:
        return reference["responses"][key]
    before = len(client.requests)
    print(f"참조 자료 수집: {key}", flush=True)
    try:
        pages = client.pages(path, params)
        reference["responses"][key] = pages
        return pages
    finally:
        reference["requests"].extend(client.requests[before:])
        save_json(destination, reference)


def prepare_reference(client, reference, destination, days):
    start, end = days[0], days[-1]
    snapshots = [("contracts_start", start), ("contracts_end", end)]
    point = start + timedelta(days=90)
    while point < end:
        snapshots.append(("contracts_" + point.isoformat(), point))
        point += timedelta(days=90)
    # 양 끝에 모두 존재하지 않는 중간 만기 월물도 후보에 포함한다.
    for label, point in snapshots:
        fetch(client, reference, destination, label, "/futures/v1/contracts", {
            "date": point.isoformat(), "product_code": "MGC", "active": "true",
            "type": "single", "limit": 1000})
    fetch(client, reference, destination, "schedules", "/futures/v1/schedules", {
        "product_code": "MGC", "session_end_date.gte": (start - timedelta(days=10)).isoformat(),
        "session_end_date.lte": (end + timedelta(days=1)).isoformat(), "limit": 1000})
    contracts = {}
    for label, _ in snapshots:
        for page in reference["responses"][label]:
            for item in page["results"]:
                if (item.get("product_code") == "MGC" and item.get("type") == "single"
                        and date.fromisoformat(item["first_trade_date"]) <= end
                        and start <= date.fromisoformat(item["last_trade_date"]) <= end + timedelta(days=120)):
                    contracts[item["ticker"]] = item
    reference["candidate_contracts"] = sorted(contracts.values(), key=lambda r: r["last_trade_date"])
    if not contracts:
        raise CollectionError("수집 기간의 MGC 후보 월물을 찾지 못했습니다.")
    for ticker in contracts:
        fetch(client, reference, destination, "daily_" + ticker,
              "/futures/v1/aggs/" + ticker, {
                  "resolution": "1session", "window_start.gte": (start - timedelta(days=11)).isoformat(),
                  "window_start.lt": (end + timedelta(days=1)).isoformat(),
                  "limit": 50000, "sort": "window_start.asc"})
    reference["state"] = "REFERENCE_READY"
    save_json(destination, reference)


def records(pages):
    return [row for page in pages for row in page["results"]]


def make_plan(reference, days):
    """같은 상품명의 중복 일정은 제거하고 실제 일별 개장 구간을 만든다."""
    chicago = ZoneInfo("America/Chicago")
    early_closes_ct = {date(2026, 6, 19): clock_time(12),
                       date(2026, 7, 3): clock_time(12),
                       date(2026, 9, 7): clock_time(13, 30)}
    adjustments = []
    events = {}
    for item in records(reference["responses"]["schedules"]):
        key = (item["session_end_date"], item["event"], item["timestamp"])
        events[key] = item
    grouped = {}
    for item in events.values():
        grouped.setdefault(item["session_end_date"], []).append(item)
    intervals, bounds = [], {}
    for session, items in sorted(grouped.items()):
        opens = sorted(datetime.fromisoformat(x["timestamp"]).astimezone(UTC)
                       for x in items if x["event"] == "open")
        closes = sorted(datetime.fromisoformat(x["timestamp"]).astimezone(UTC)
                        for x in items if x["event"] == "close")
        preopens = sorted(datetime.fromisoformat(x["timestamp"]).astimezone(UTC)
                          for x in items if x["event"] == "pre_open")
        segments = []
        for opening in opens:
            local = opening.astimezone(chicago)
            # 공급자 일정의 토요일 특별 이벤트를 정규 금속 거래 시간과 구분한다.
            if local.weekday() == 5 or (local.weekday() == 6 and local.hour < 17):
                continue
            nominal_day = local.date() + timedelta(days=1) if local.hour >= 17 else local.date()
            nominal_close = datetime.combine(nominal_day, clock_time(16), chicago).astimezone(UTC)
            following = [x for x in closes if x > opening]
            if not following:
                raise CollectionError("개장 일정에 대응하는 종료 시각이 없습니다.")
            closing = min(following[0], nominal_close)
            # 휴일에는 종료 이벤트 없이 같은 세션의 pre_open으로 전환하기도 한다.
            # pre_open에서는 주문 매칭이 없으므로 다음 전환부터 거래 가능 봉을 기대하지 않는다.
            state_changes = [x for x in preopens if opening < x < closing]
            if state_changes:
                state_close = state_changes[0]
                adjustments.append({"local_date": str(nominal_day), "from_close_utc": closing.isoformat(),
                                    "corrected_close_utc": state_close.isoformat(),
                                    "reason": "같은 CME 세션의 pre_open 상태 전환을 거래 구간 종료로 적용",
                                    "session_end_date": session, "event": "pre_open",
                                    "event_timestamp_utc": state_close.isoformat(),
                                    "source": "https://massive.com/docs/rest/futures/schedules",
                                    "state_definition_source": "https://www.cmegroup.com/trading-hours.html",
                                    "source_scope": "공급자 원본 상태 전환 시각. CME는 pre-open 중 주문 매칭이 없음을 명시."})
                closing = state_close
            if nominal_day in early_closes_ct:
                holiday_close = datetime.combine(nominal_day, early_closes_ct[nominal_day], chicago).astimezone(UTC)
                if holiday_close < closing:
                    adjustments.append({"local_date": str(nominal_day), "from_close_utc": closing.isoformat(),
                                        "corrected_close_utc": holiday_close.isoformat(),
                                        "reason": "공급자 일정에서 누락된 휴일 조기 종료 보완",
                                        "source": "https://github.com/rsheftel/pandas_market_calendars/issues/464",
                                        "source_scope": "CME 2026 일정 대조를 근거로 수정된 공개 캘린더. CME 원본 시간행 직접 추출은 아님."})
                closing = min(closing, holiday_close)
            if closing <= opening:
                continue
            segments.append((opening, closing))
            intervals.append((opening, closing, session))
        if segments:
            bounds[session] = (min(a for a, b in segments), max(b for a, b in segments))
    volumes = {}
    for contract in reference["candidate_contracts"]:
        ticker = contract["ticker"]
        rows = records(reference["responses"]["daily_" + ticker])
        daily = {}
        for row in rows:
            session = row["session_end_date"]
            volume = row["volume"]
            if session in daily or int(volume) != volume or volume < 0:
                raise CollectionError("일별 거래량 또는 날짜가 올바르지 않습니다.")
            daily[session] = int(volume)
        volumes[ticker] = daily
    plan = {}
    for session, (opening, closing) in sorted(bounds.items()):
        past = [key for key, value in bounds.items()
                if value[1] <= opening and any(key in d for d in volumes.values())]
        if not past:
            continue
        source_session = max(past, key=lambda key: bounds[key][1])
        valid = [c for c in reference["candidate_contracts"]
                 if c["first_trade_date"] <= session <= c["last_trade_date"]]
        valid.sort(key=lambda c: (-volumes[c["ticker"]].get(source_session, 0), c["last_trade_date"]))
        if not valid or volumes[valid[0]["ticker"]].get(source_session, 0) <= 0:
            raise CollectionError("직전 완료 세션의 거래량으로 월물을 선택할 수 없습니다.")
        ticker = valid[0]["ticker"]
        plan[session] = dict(ticker=ticker, source_session=source_session,
                             source_session_closed_utc=bounds[source_session][1].isoformat(),
                             first_open_utc=opening.isoformat(), last_close_utc=closing.isoformat(),
                             previous_session_volumes={t: v.get(source_session, 0) for t, v in volumes.items()})
    start = datetime.combine(days[0], clock_time(), KST).astimezone(UTC)
    end = datetime.combine(days[-1] + timedelta(days=1), clock_time(), KST).astimezone(UTC)
    slots = {}
    for opening, closing, session in intervals:
        if closing <= start or opening >= end:
            continue
        if session not in plan:
            raise CollectionError("수집 대상 개장 구간의 월물이 선택되지 않았습니다.")
        moment = max(start, opening)
        while moment < min(end, closing):
            if moment in slots:
                raise CollectionError(f"거래소 일정의 거래 구간이 중복됩니다: {moment.isoformat()} ({slots[moment][0]} / {session})")
            slots[moment] = (session, plan[session]["ticker"])
            moment += timedelta(minutes=5)
    reference["selection_rule"] = "HIGHEST_VOLUME_AMONG_CANDIDATES_IN_PREVIOUS_FULLY_CLOSED_CME_SESSION"
    reference["calendar_adjustments"] = adjustments
    reference["candidate_scope"] = "시작일·종료일 및 90일 간격 중간 계약 목록에서 해당 기간~종료 후 120일 사이 만기인 MGC 단일계약. 전체 원월물 우선 비교는 아님."
    reference["session_contract_plan"] = plan
    reference["price_basis"] = "ACTUAL_CONTRACT_PRICES_UNADJUSTED; DO_NOT_COMPUTE_RETURNS_ACROSS_ROLL_BOUNDARIES"
    return slots, volumes


def source_path(value):
    """저장된 상대경로는 프로젝트 밖을 가리킬 수 없다."""
    path = (ROOT / Path(str(value).replace("\\", "/"))).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise CollectionError("재사용 자료 경로가 프로젝트 범위를 벗어납니다.")
    return path


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_source(path, document):
    meta = document["metadata"]
    csv_path = path.with_suffix(".csv")
    if meta.get("interval") != "5min" or file_hash(csv_path) != meta["csv_sha256"]:
        raise CollectionError("기존 CSV 해시 또는 5분봉 수집 기록이 일치하지 않습니다.")
    dates = [date.fromisoformat(x) for x in meta["target_dates_kst"]]
    if (not dates or dates != sorted(set(dates)) or any(d.weekday() >= 5 for d in dates)
            or len(dates) != meta["trading_days"]):
        raise CollectionError("재사용 자료의 한국시간 평일 목록이 올바르지 않습니다.")
    if "segments" in document:
        if meta.get("state") != "COLLECTED":
            raise CollectionError("완료되지 않은 장기 자료는 재사용하지 않습니다.")
        reference = json.loads(source_path(meta["calendar_reference"]).read_text(encoding="utf-8"))
        if (reference.get("state") != "VERIFIED"
                or reference.get("quality", {}).get("csv_sha256") != meta["csv_sha256"]):
            raise CollectionError("기존 장기 자료의 VERIFIED 품질 기록 또는 CSV 해시가 일치하지 않습니다.")
        if reference.get("target_dates_kst", meta["target_dates_kst"]) != meta["target_dates_kst"]:
            raise CollectionError("기존 참조 자료와 봉 자료의 날짜 목록이 다릅니다.")
    elif meta.get("all_pages_received") is not True:
        raise CollectionError("기존 단일월물 자료의 전체 페이지 수집이 확인되지 않았습니다.")
    return csv_path


def load_raw_sources(path, document=None, _ancestors=None, _visited=None):
    """중첩 재사용 JSON/CSV의 해시를 확인하고 원본 API 페이지를 펼친다."""
    path = path.resolve()
    ancestors = set() if _ancestors is None else set(_ancestors)
    visited = set() if _visited is None else _visited
    if path in ancestors or path in visited:
        raise CollectionError("재사용 자료의 순환 참조 또는 중복 참조를 발견했습니다.")
    ancestors.add(path)
    visited.add(path)
    document = document if document is not None else json.loads(path.read_text(encoding="utf-8"))
    verify_source(path, document)
    inputs = []
    if "segments" in document:
        for key, part in document["segments"].items():
            lower = datetime.fromisoformat(part["start_utc"]).astimezone(UTC)
            upper = datetime.fromisoformat(part["end_utc"]).astimezone(UTC)
            expected_key = f"{part['ticker']}|{lower.isoformat()}|{upper.isoformat()}"
            if key != expected_key or lower >= upper:
                raise CollectionError("기존 수집 구간의 식별자 또는 범위가 올바르지 않습니다.")
            inputs.append((part["ticker"], lower, upper, part["pages"]))
        for member in document.get("reused_sources", []):
            child = source_path(member["json"])
            csv_path = source_path(member["csv"])
            if (file_hash(child) != member["json_sha256"]
                    or file_hash(csv_path) != member["csv_sha256"]
                    or csv_path != child.with_suffix(".csv")):
                raise CollectionError("중첩 재사용 자료의 JSON/CSV 해시 또는 경로가 일치하지 않습니다.")
            if "reference" in member:
                if file_hash(source_path(member["reference"])) != member["reference_sha256"]:
                    raise CollectionError("재사용 참조 자료의 해시가 변경되었습니다.")
            inputs.extend(load_raw_sources(child, _ancestors=ancestors, _visited=visited))
    else:
        meta = document["metadata"]
        inputs.append((meta["ticker"], datetime.fromisoformat(meta["start_utc_inclusive"]).astimezone(UTC),
                       datetime.fromisoformat(meta["end_utc_exclusive"]).astimezone(UTC),
                       document["aggregate_pages"]))
    return inputs


def normalized_sources(inputs, start, end):
    normalized = {}
    for ticker, lower, upper, pages in inputs:
        rows = normalize(pages, ticker, lower, upper, 5)
        raw = {int(x["window_start"]): x for x in records(pages)}
        for row in rows:
            moment = datetime.fromisoformat(row["start_utc"])
            if not start <= moment < end:
                continue
            if moment in normalized:
                raise CollectionError("기존 자료와 추가 자료의 시각이 중복됩니다.")
            row["cme_session_date"] = raw[int(nanoseconds(moment))]["session_end_date"]
            row["roll_boundary"] = False
            normalized[moment] = row
    return normalized


def mark_rolls(rows):
    boundaries, previous = [], None
    for row in rows:
        row["roll_boundary"] = bool(previous and row["ticker"] != previous["ticker"])
        if row["roll_boundary"]:
            boundaries.append({"at_kst": row["start_kst"], "from": previous["ticker"], "to": row["ticker"],
                               "previous_close": previous["close"], "new_open": row["open"]})
        previous = row
    return boundaries


def check_preserved(csv_path, rows, allow_first_roll_change=False):
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        old_rows = list(csv.DictReader(handle))
    merged = {r["start_kst"]: r for r in rows}
    seen = set()
    for index, old in enumerate(old_rows):
        if old["start_kst"] in seen:
            raise CollectionError("기존 CSV에 중복 시각이 있습니다.")
        seen.add(old["start_kst"])
        new = merged.get(old["start_kst"])
        for key, value in old.items():
            if allow_first_roll_change and index == 0 and key == "roll_boundary":
                continue
            if new is None or key not in new or str(new[key]) != value:
                raise CollectionError("병합 자료에 기존 CSV의 모든 열이 동일하게 보존되지 않았습니다.")
    return old_rows


def load_reused(days):
    sources = []
    for path in sorted((ROOT / "data" / "bars_5min").glob("MGC*_5min.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        meta = doc.get("metadata", {})
        count = meta.get("trading_days", 0)
        if not isinstance(count, int) or not 20 <= count <= min(120, len(days) - 1) or meta.get("interval") != "5min":
            continue
        existing_days = {date.fromisoformat(x) for x in meta.get("target_dates_kst", [])}
        if not existing_days or not existing_days.issubset(set(days)) or max(existing_days) != days[-1]:
            continue
        if "segments" in doc:
            if meta.get("state") != "COLLECTED":
                continue
            checked = json.loads(source_path(meta["calendar_reference"]).read_text(encoding="utf-8"))
            if checked.get("state") != "VERIFIED":
                continue
        sources.append((count, path, path.with_suffix(".csv"), doc))
    if not sources:
        raise CollectionError("재사용할 검증된 기존 20~120일 자료가 없습니다.")
    largest = max(x[0] for x in sources)
    selected = [x for x in sources if x[0] == largest]
    if len(selected) != 1:
        raise CollectionError("가장 큰 재사용 자료를 하나로 확정하지 못했습니다.")
    _, path, csv_path, doc = selected[0]
    inputs = load_raw_sources(path, doc)
    meta = doc["metadata"]
    start = datetime.fromisoformat(meta["start_utc_inclusive"]).astimezone(UTC)
    end = datetime.fromisoformat(meta["end_utc_exclusive"]).astimezone(UTC)
    expected_start = datetime.combine(min(date.fromisoformat(x) for x in meta["target_dates_kst"]), clock_time(), KST).astimezone(UTC)
    expected_end = datetime.combine(days[-1] + timedelta(days=1), clock_time(), KST).astimezone(UTC)
    if start != expected_start or end != expected_end:
        raise CollectionError("재사용 자료의 시작·종료 범위가 날짜 목록과 다릅니다.")
    normalized = normalized_sources(inputs, start, end)
    dates = set(meta["target_dates_kst"])
    rows = [normalized[t] for t in sorted(normalized) if normalized[t]["start_kst"][:10] in dates]
    mark_rolls(rows)
    old_rows = check_preserved(csv_path, rows)
    if len(old_rows) != len(rows) or len(rows) != meta["bars"] or {r["start_kst"][:10] for r in rows} != dates:
        raise CollectionError("재사용 자료의 날짜 또는 원본/CSV 행 개수가 일치하지 않습니다.")
    print(f"기존 {largest}평일 {len(rows):,}봉 해시·전체 열 검증 완료: 재사용", flush=True)
    return path, csv_path, doc


def collect_bars(client, reference, destination, days, slots):
    source_json, source_csv, reused = load_reused(days)
    reused_start = datetime.fromisoformat(reused["metadata"]["start_utc_inclusive"])
    start = datetime.combine(days[0], clock_time(), KST).astimezone(UTC)
    end = datetime.combine(days[-1] + timedelta(days=1), clock_time(), KST).astimezone(UTC)
    reused_end = datetime.fromisoformat(reused["metadata"]["end_utc_exclusive"]).astimezone(UTC)
    cached = normalized_sources(load_raw_sources(source_json, reused), reused_start, reused_end)
    old_plan = {}
    if "segments" in reused:
        old_reference = json.loads(source_path(reused["metadata"]["calendar_reference"]).read_text(encoding="utf-8"))
        old_plan = old_reference.get("session_contract_plan", {})
    for moment, row in cached.items():
        selection = slots.get(moment)
        if selection is None or selection[1] != row["ticker"]:
            raise CollectionError("기존 자료의 봉과 확장한 거래 일정·월물 선택이 일치하지 않습니다.")
    for moment, (session, ticker) in slots.items():
        if reused_start <= moment < reused_end:
            previous_ticker = (old_plan.get(session, {}).get("ticker")
                               or cached.get(moment, {}).get("ticker") or reused["metadata"].get("ticker"))
            if previous_ticker is None or previous_ticker != ticker:
                raise CollectionError("기존 구간의 월물 선택 계획이 변경되었습니다.")
    raw_path = ROOT / "data" / "bars_5min" / (destination.stem + "_5min.json")
    provenance = {"json": str(source_json.relative_to(ROOT)), "json_sha256": file_hash(source_json),
                  "csv": str(source_csv.relative_to(ROOT)), "csv_sha256": file_hash(source_csv)}
    if reused["metadata"].get("calendar_reference"):
        reused_reference = source_path(reused["metadata"]["calendar_reference"])
        provenance.update(reference=str(reused_reference.relative_to(ROOT)), reference_sha256=file_hash(reused_reference))
    if raw_path.exists():
        bundle = json.loads(raw_path.read_text(encoding="utf-8"))
        previous_sources = bundle.get("reused_sources", [])
        if (len(previous_sources) != 1
                or any(provenance.get(k) != v for k, v in previous_sources[0].items())
                or any(previous_sources[0].get(k) != provenance[k]
                       for k in ("json", "json_sha256", "csv", "csv_sha256"))):
            raise CollectionError("재개할 수집 파일의 재사용 원본 또는 해시가 변경되었습니다.")
    else:
        bundle = {"metadata": {"state": "IN_PROGRESS"}, "segments": {},
                  "reused_sources": [provenance]}
    groups = []
    for moment, (session, ticker) in sorted(slots.items()):
        if moment >= reused_start:
            continue
        if not groups or groups[-1]["ticker"] != ticker:
            groups.append({"ticker": ticker, "start": moment, "end": moment + timedelta(minutes=5)})
        else:
            groups[-1]["end"] = moment + timedelta(minutes=5)
    group_keys = {f"{g['ticker']}|{g['start'].isoformat()}|{g['end'].isoformat()}" for g in groups}
    if not set(bundle["segments"]).issubset(group_keys):
        raise CollectionError("재개할 추가 수집 구간이 현재 월물 계획과 다르거나 기존 자료와 중첩됩니다.")
    for index, group in enumerate(groups, 1):
        key = f"{group['ticker']}|{group['start'].isoformat()}|{group['end'].isoformat()}"
        if key in bundle["segments"]:
            part = bundle["segments"][key]
            if (part["ticker"] != group["ticker"] or part["start_utc"] != group["start"].isoformat()
                    or part["end_utc"] != group["end"].isoformat()):
                raise CollectionError("저장된 추가 수집 구간의 범위 또는 월물이 변경되었습니다.")
            normalize(part["pages"], part["ticker"], group["start"], group["end"], 5)
            print(f"추가 구간 {index}/{len(groups)}: 저장된 {group['ticker']} 페이지 재사용", flush=True)
            continue
        print(f"추가 구간 {index}/{len(groups)} 수집: {group['ticker']} {group['start'].isoformat()} ~ {group['end'].isoformat()}", flush=True)
        before = len(client.requests)
        try:
            pages = client.pages("/futures/v1/aggs/" + group["ticker"], {
                "resolution": "5min", "window_start.gte": nanoseconds(group["start"]),
                "window_start.lt": nanoseconds(group["end"]), "limit": 50000, "sort": "window_start.asc"})
            normalize(pages, group["ticker"], group["start"], group["end"], 5)
            bundle["segments"][key] = {"ticker": group["ticker"], "start_utc": group["start"].isoformat(),
                                       "end_utc": group["end"].isoformat(), "pages": pages}
            save_json(raw_path, bundle)
        finally:
            reference["requests"].extend(client.requests[before:])
            save_json(destination, reference)
    return raw_path, bundle, (source_json, source_csv, reused), start, end


def materialize(reference, destination, days, slots, volumes, raw_path, bundle, reused_source, start, end):
    source_json, source_csv, reused = reused_source
    inputs = [(part["ticker"], datetime.fromisoformat(part["start_utc"]),
               datetime.fromisoformat(part["end_utc"]), part["pages"])
              for part in bundle["segments"].values()]
    inputs.extend(load_raw_sources(source_json, reused))
    normalized = normalized_sources(inputs, start, end)
    for moment, row in normalized.items():
        selection = slots.get(moment)
        # 공급자 일정 누락은 숨기지 않고 아래 품질 결과에 그대로 남긴다.
        if selection is not None and selection[1] != row["ticker"]:
            raise CollectionError("월물 선택 구간과 실제 받은 봉의 월물이 다릅니다.")
    dates = {str(x) for x in days}
    rows = [normalized[t] for t in sorted(normalized) if normalized[t]["start_kst"][:10] in dates]
    if {r["start_kst"][:10] for r in rows} != dates:
        raise CollectionError(f"요청한 한국시간 {len(days)}평일 중 봉이 없는 날짜가 있습니다.")
    boundaries = mark_rolls(rows)
    old_rows = check_preserved(source_csv, rows, allow_first_roll_change=True)
    expected = {t for t in slots if t.astimezone(KST).date().isoformat() in dates}
    observed = {datetime.fromisoformat(r["start_utc"]) for r in rows}
    absent = sorted(expected - observed)
    unexpected = sorted(observed - expected)
    daily = []
    for day in days:
        subset = [r for r in rows if r["start_kst"][:10] == str(day)]
        daily.append({"date_kst": str(day), "bars": len(subset),
                      "tickers": sorted({r["ticker"] for r in subset}),
                      "volume": sum(r["volume"] for r in subset)})
    counts = {}
    for r in rows:
        info = counts.setdefault(r["ticker"], {"bars": 0, "dates": set(), "first_kst": r["start_kst"], "last_kst": r["start_kst"]})
        info["bars"] += 1
        info["dates"].add(r["start_kst"][:10])
        info["last_kst"] = r["start_kst"]
    for info in counts.values():
        info["dates"] = sorted(info["dates"])
    # 시작~종료 구간에 완전히 포함되는 세션만 같은 공급자의 별도 일봉 API와 대조한다.
    session_checks = []
    for session, plan in reference["session_contract_plan"].items():
        opening = datetime.fromisoformat(plan["first_open_utc"])
        closing = datetime.fromisoformat(plan["last_close_utc"])
        if not start <= opening < closing <= end:
            continue
        ticker = plan["ticker"]
        sample = [r for r in normalized.values() if r["ticker"] == ticker and r["cme_session_date"] == session]
        if not sample:
            continue
        total = sum(r["volume"] for r in sample)
        official = volumes[ticker].get(session)
        session_checks.append({"session_end_date": session, "ticker": ticker,
                               "intraday_volume": total, "session_volume": official,
                               "equal": official == total})
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=(*FIELDS, "cme_session_date", "roll_boundary"))
    writer.writeheader()
    writer.writerows(rows)
    content = stream.getvalue().encode("utf-8-sig")
    csv_path = raw_path.with_suffix(".csv")
    temporary = csv_path.with_suffix(".csv.tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(csv_path)
    finally:
        temporary.unlink(missing_ok=True)
    reused_days = len(reused["metadata"]["target_dates_kst"])
    quality = {"dates": len(days), "bars": len(rows), "reused_days": reused_days, "reused_bars": len(old_rows),
               "new_days": len(days) - reused_days, "new_bars": len(rows) - len(old_rows),
               "duplicate_timestamps": 0, "invalid_ohlcv": 0, "existing_20days_preserved": True,
               "reused_source_rows_preserved": True,
               "reused_source_json": str(source_json.relative_to(ROOT)),
               "reused_source_json_sha256": file_hash(source_json),
               "reused_source_csv_sha256": file_hash(source_csv),
               "expected_scheduled_slots": len(expected), "observed_scheduled_slots": len(expected & observed),
               "scheduled_slots_without_bars": [t.astimezone(KST).isoformat() for t in absent],
               "bars_outside_provider_schedule": [t.astimezone(KST).isoformat() for t in unexpected],
               "session_volume_checks": session_checks,
               "session_volume_mismatch_count": sum(not r["equal"] for r in session_checks),
               "zero_fill_applied": False, "all_api_pages_received": True,
               "configured_minimum_request_interval_seconds": 13,
               "collector_code_sha256": hashlib.sha256((ROOT / "data" / "code" / "history.py").read_bytes()).hexdigest(),
               "calendar_note": "한국시간 평일 00~24시 기준. CME 세션일과 다름. 무거래 구간은 봉이 생성되지 않음.",
               "csv_sha256": hashlib.sha256(content).hexdigest(), "daily": daily,
               "contracts": counts, "roll_boundaries": boundaries,
               "raw_non_target_date_bars": len(normalized) - len(rows)}
    previous_metadata = bundle.get("metadata", {})
    collected_at = (previous_metadata.get("collected_at_utc")
                    if previous_metadata.get("csv_sha256") == quality["csv_sha256"] else None)
    bundle["metadata"] = {"state": "COLLECTED", "provider": "Massive Futures REST API", "product": "MGC",
                          "interval": "5min", "trading_days": len(days), "target_dates_kst": sorted(dates),
                          "first_bar_kst": rows[0]["start_kst"], "last_bar_kst": rows[-1]["start_kst"],
                          "start_utc_inclusive": start.isoformat(), "end_utc_exclusive": end.isoformat(),
                          "bars": len(rows), "csv_sha256": quality["csv_sha256"],
                          "price_basis": reference["price_basis"],
                          "calendar_reference": str(destination.relative_to(ROOT)),
                          "collected_at_utc": collected_at or datetime.now(UTC).isoformat()}
    save_json(raw_path, bundle)
    reference["quality"] = quality
    reference["state"] = ("COLLECTED_PENDING_REVIEW" if absent or unexpected
                          or quality["session_volume_mismatch_count"] or not session_checks else "VERIFIED")
    quality["session_volume_check_scope"] = "같은 Massive 공급자의 5분봉 합계와 1session 집계 비교. 독립 거래소 원자료 대조가 아님."
    reference["csv"] = str(csv_path.relative_to(ROOT))
    reference["raw_json"] = str(raw_path.relative_to(ROOT))
    save_json(destination, reference)
    print(json.dumps({"state": reference["state"], "range_kst": [str(days[0]), str(days[-1])],
                      "days": len(days), "bars": len(rows), "reused_bars": len(old_rows),
                      "tickers": sorted(counts), "missing_scheduled_slots": len(absent),
                      "outside_schedule": len(unexpected),
                      "session_volume_mismatches": quality["session_volume_mismatch_count"],
                      "csv": str(csv_path)}, ensure_ascii=False, indent=2), flush=True)


def review_gaps(client, reference, destination):
    """누락 구간의 재조회 증거만 저장한다. 기존 봉·품질 판정은 수정하지 않는다."""
    quality = reference.get("quality", {})
    if "scheduled_slots_without_bars" not in quality:
        raise CollectionError("누락 진단에는 기존 수집 품질 결과가 필요합니다.")
    moments = [datetime.fromisoformat(x).astimezone(UTC)
               for x in quality["scheduled_slots_without_bars"]]
    if len(moments) != len(set(moments)):
        raise CollectionError("누락 목록에 중복 시각이 있습니다.")
    groups = []
    for moment in sorted(moments):
        candidates = {p["ticker"] for p in reference["session_contract_plan"].values()
                      if datetime.fromisoformat(p["first_open_utc"]) <= moment
                      < datetime.fromisoformat(p["last_close_utc"])}
        if len(candidates) != 1:
            raise CollectionError("누락 시각의 거래월물을 하나로 확정하지 못했습니다.")
        ticker = next(iter(candidates))
        if (not groups or groups[-1]["ticker"] != ticker
                or groups[-1]["missing"][-1] + timedelta(minutes=5) != moment):
            groups.append({"ticker": ticker, "missing": [moment]})
        else:
            groups[-1]["missing"].append(moment)
    paths = {name: source_path(reference[name]) for name in ("csv", "raw_json")}
    original_hashes = {name: file_hash(path) for name, path in paths.items()}
    review = reference.setdefault("gap_review", {"responses": {}, "requests": []})
    review.setdefault("responses", {})
    review.setdefault("requests", [])
    if review.get("source_hashes", original_hashes) != original_hashes:
        raise CollectionError("누락 진단 이후 기존 CSV 또는 원본 JSON이 변경되었습니다.")
    review["source_hashes"] = original_hashes
    review["state_before_review"] = reference["state"]
    review["purpose"] = "DIAGNOSTIC_ONLY_NO_BAR_REPAIR_NO_QUALITY_PROMOTION"
    review["padding_minutes"] = 15
    diagnoses = []
    for index, group in enumerate(groups, 1):
        lower = group["missing"][0] - timedelta(minutes=15)
        upper = group["missing"][-1] + timedelta(minutes=20)
        by_resolution = {}
        for resolution, minutes in (("5min", 5), ("1min", 1)):
            key = f"{group['ticker']}|{resolution}|{lower.isoformat()}|{upper.isoformat()}"
            if key not in review["responses"]:
                print(f"누락 진단 {index}/{len(groups)}: {group['ticker']} {resolution} 재조회", flush=True)
                before = len(client.requests)
                try:
                    pages = client.pages("/futures/v1/aggs/" + group["ticker"], {
                        "resolution": resolution, "window_start.gte": nanoseconds(lower),
                        "window_start.lt": nanoseconds(upper), "limit": 50000,
                        "sort": "window_start.asc"})
                    review["responses"][key] = pages
                    normalize(pages, group["ticker"], lower, upper, minutes)
                finally:
                    new_requests = client.requests[before:]
                    review["requests"].extend(new_requests)
                    reference["requests"].extend(new_requests)
                    save_json(destination, reference)
            else:
                print(f"누락 진단 {index}/{len(groups)}: 저장된 {resolution} 응답 재사용", flush=True)
            rows = normalize(review["responses"][key], group["ticker"], lower, upper, minutes)
            by_resolution[resolution] = {datetime.fromisoformat(row["start_utc"]) for row in rows}
        reappeared = [t.astimezone(KST).isoformat() for t in group["missing"]
                      if t in by_resolution["5min"]]
        coverage = []
        for moment in group["missing"]:
            expected = {moment + timedelta(minutes=i) for i in range(5)}
            present = expected & by_resolution["1min"]
            coverage.append({"bar_start_kst": moment.astimezone(KST).isoformat(),
                             "expected_minutes": 5, "observed_minutes": len(present),
                             "missing_minute_starts_kst": [t.astimezone(KST).isoformat()
                                                           for t in sorted(expected - present)]})
        diagnoses.append({"ticker": group["ticker"], "start_utc_inclusive": lower.isoformat(),
                          "end_utc_exclusive": upper.isoformat(), "missing_5min_count": len(group["missing"]),
                          "reappeared_5min_starts_kst": reappeared,
                          "still_missing_5min_starts_kst": [t.astimezone(KST).isoformat() for t in group["missing"]
                                                           if t not in by_resolution["5min"]],
                          "received_5min_bars": len(by_resolution["5min"]),
                          "received_1min_bars": len(by_resolution["1min"]),
                          "one_minute_coverage": coverage})
    if any(file_hash(path) != original_hashes[name] for name, path in paths.items()):
        raise CollectionError("누락 진단 도중 기존 CSV 또는 원본 JSON의 해시가 변경되었습니다.")
    review["diagnoses"] = diagnoses
    review["reviewed_at_utc"] = datetime.now(UTC).isoformat()
    review["interpretation"] = "재조회 공급자 응답 비교만 수행. 무거래·거래소 장애·공급자 누락의 원인은 별도 근거 없이 단정하지 않음."
    save_json(destination, reference)
    print(json.dumps({"state": reference["state"], "source_files_unchanged": True,
                      "gap_review": [{"ticker": row["ticker"], "missing_5min_count": row["missing_5min_count"],
                                      "reappeared_5min_count": len(row["reappeared_5min_starts_kst"]),
                                      "still_missing_5min_count": len(row["still_missing_5min_starts_kst"]),
                                      "windows_with_any_1min_data": sum(bool(item["observed_minutes"])
                                                                       for item in row["one_minute_coverage"])}
                                     for row in diagnoses],
                      "details": str(destination)}, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--trading-days", type=int, default=120)
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--review-gaps", action="store_true")
    args = parser.parse_args()
    try:
        if args.review_gaps and (args.verify_only or args.reference_only):
            raise CollectionError("--review-gaps는 --verify-only 또는 --reference-only와 함께 지정할 수 없습니다.")
        if not 21 <= args.trading_days <= 240 or args.date.weekday() >= 5:
            raise CollectionError("마지막 평일과 21~240일의 수집 일수를 지정하세요.")
        days = weekdays(args.date, args.trading_days)
        label = f"MGC_{days[0]}_{days[-1]}_{len(days)}days"
        destination = ROOT / "data" / "reference" / (label + ".json")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            reference = json.loads(destination.read_text(encoding="utf-8"))
        else:
            reference = {"state": "IN_PROGRESS", "target_dates_kst": [str(d) for d in days],
                         "date_basis": "KST_CALENDAR_WEEKDAYS_00_24", "responses": {}, "requests": []}
        client = Client("" if args.verify_only else api_key())
        if reference["requests"]:
            last_request = datetime.fromisoformat(reference["requests"][-1]["requested_at_utc"])
            remaining = 13 - (datetime.now(UTC) - last_request).total_seconds()
            client.next_request = time.monotonic() + max(0, remaining)
        if args.review_gaps:
            review_gaps(client, reference, destination)
            return 0 if reference["state"] == "VERIFIED" else 2
        if not args.verify_only:
            prepare_reference(client, reference, destination, days)
        slots, volumes = make_plan(reference, days)
        save_json(destination, reference)
        if args.reference_only:
            print(json.dumps({"state": reference["state"], "range_kst": [str(days[0]), str(days[-1])],
                              "candidates": [r["ticker"] for r in reference["candidate_contracts"]],
                              "selected": sorted({p["ticker"] for p in reference["session_contract_plan"].values()}),
                              "requests_this_run": len(client.requests)}, ensure_ascii=False, indent=2), flush=True)
            return 0
        if args.verify_only:
            client.get = lambda *a, **kw: (_ for _ in ()).throw(CollectionError("검증 모드에서는 API를 호출하지 않습니다."))
        raw_path, bundle, reused_source, start, end = collect_bars(client, reference, destination, days, slots)
        materialize(reference, destination, days, slots, volumes, raw_path, bundle, reused_source, start, end)
        return 0 if reference["state"] == "VERIFIED" else 2
    except (CollectionError, OSError, ValueError, KeyError, TypeError) as exc:
        print("수집 중단: " + (str(exc) if isinstance(exc, CollectionError) else type(exc).__name__), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
