"""3개월 가상 원장의 공통일과 비용을 표준 라이브러리로 재계산한다."""
import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from backtest.mapping_input import bundled_mapping

RESULTS = Path(__file__).resolve().parent / "results"
START, END = date(2026, 9, 1), date(2026, 11, 29)
# 틱당 달러 손익, 계약당 편도 수수료 가정
COSTS = {"ZT": (Decimal("7.8125"), Decimal("2.50")),
         "MES": (Decimal("1.25"), Decimal("1.25"))}
PNL = ("gross_usd", "after_fee_usd", "net_usd")


def check_case(ledger, common):
    """Actual frozen relation evidence; no fresh LLM or statistics calls."""
    bundled_mapping()
    frozen = RESULTS.parent / 'backtest' / 'frozen'
    for name, digest in json.loads((frozen / 'HASHES.json').read_text(encoding='utf-8')).items():
        require(hashlib.sha256((frozen / name).read_bytes()).hexdigest() == digest,
                f'동결 증빙 해시 불일치: {name}')
    with (frozen / 'CASE_20260916.csv').open(encoding='utf-8', newline='') as stream:
        case = next(r for r in csv.DictReader(stream) if r['leader'] == 'KXRECSSNBER-26')
    require(Decimal(case['old_price']) == Decimal('.04') and Decimal(case['new_price']) == Decimal('.09'), '사례 확률 불일치')
    require(Decimal(case['rank']) == 4 and Decimal(case['hybrid_rank']) == 1, '사례 순위 불일치')
    require(Decimal(case['stat_sign']) == 1 and Decimal(case['mapping_sign']) == -1 and Decimal(case['stat_vote']) == -1, '사례 매도 부호 불일치')
    by_key = {(r['signal_date_kst'], r['asset'], r['strategy']): r for r in ledger}
    differences = []
    for day in sorted(common):
        for asset in COSTS:
            stat = by_key[day, asset, '통계로 관계와 방향 선정']
            hybrid = by_key[day, asset, 'LLM으로 관계 선정']
            diff = Decimal(hybrid['net_usd']) - Decimal(stat['net_usd'])
            if stat['action'] != hybrid['action']:
                differences.append((day, asset, stat['action'], hybrid['action'], diff))
            else:
                require(diff == 0, '동일 행동 손익 불일치')
    require(differences == [('2026-09-16', 'ZT', 'WAIT', 'SELL', Decimal('284.0625'))], '차이 거래 불일치')


def read_rows(name):
    with (RESULTS / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_trade(row):
    """move_ticks는 청산 시가에서 진입 시가를 뺀 가격 변화의 틱 수다."""
    recorded = [row[key] for key in PNL]
    if row["evaluable"] == "False":
        require(not any(recorded), "평가 불가 행에 손익이 있습니다.")
        return
    require(row["evaluable"] == "True", "평가 상태 오류")
    direction = {"BUY": 1, "SELL": -1, "WAIT": 0}[row["action"]]
    if direction:
        tick_value, fee = COSTS[row["asset"]]
        gross = direction * int(row["move_ticks"]) * tick_value
        after_fee = gross - 2 * fee
        expected = [gross, after_fee, after_fee - 2 * tick_value]
    else:
        expected = [0, 0, 0]
    require(list(map(Decimal, recorded)) == expected,
            f"손익 불일치 {row['signal_date_kst']} {row['asset']} {row['strategy']}")


def verify():
    ledger = read_rows("signal_ledger.csv")
    targets = read_rows("performance.csv")
    strategies = {r["strategy"] for r in targets}
    require(len(strategies) == len(targets) == 5, "전략 누락 또는 중복")
    dates = {(START + timedelta(days=n)).isoformat()
             for n in range((END - START).days + 1)}
    expected_keys = {(d, a, s) for d in dates for a in COSTS for s in strategies}
    actual_keys = {(r["signal_date_kst"], r["asset"], r["strategy"]) for r in ledger}
    require(actual_keys == expected_keys and len(ledger) == len(expected_keys),
            "날짜·상품·전략 누락 또는 중복")

    by_date = defaultdict(list)
    for row in ledger:
        check_trade(row)
        by_date[row["signal_date_kst"]].append(row)
    common = {d for d, rows in by_date.items() if all(r["evaluable"] == "True" for r in rows)}
    total_open = sum(all(r["session_open"] == "True" for r in rows) for rows in by_date.values())
    require(total_open == 64 and len(common) == 15, "공통일 또는 개장일 불일치")
    print(f"{len(dates)}일 · {total_open}개장일 · 공통 {len(common)}일 · 원장 {len(ledger)}행")
    for ref in targets:
        method = ref["strategy"]
        sample = [r for r in ledger if r["strategy"] == method and r["signal_date_kst"] in common]
        trades = [r for r in sample if r["action"] in {"BUY", "SELL"}]
        losses = [Decimal(r["net_usd"]) for r in trades if Decimal(r["net_usd"]) < 0]
        require(len(common) == int(ref["common_days"]) and len(trades) == int(ref["trades"])
                and len(losses) == int(ref["loss_trades"]), f"{method} 집계 건수 불일치")
        for key in PNL:
            require(sum(Decimal(r[key]) for r in sample) == Decimal(ref[key]),
                    f"{method} {key} 합계 불일치")
        if losses:
            require(abs(sum(losses) / len(losses) - Decimal(ref["mean_loss_usd"]))
                    < Decimal("0.000001"), f"{method} 평균 손실 불일치")
        else:
            require(ref["mean_loss_usd"] == "", f"{method} 손실 거래 분모 오류")
        print(f"{method} | {len(trades)}건 | 비용 후 USD {Decimal(ref['net_usd']):+,.4f}")
    check_case(ledger, common)
    print("9/16: 4% → 9%, 4위 → 1위, ZT 관망 → 매도, 차이 +284.0625 USD")
    print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true", help="포함된 파생 원장 검산 (표준 라이브러리만 사용)")
    mode.add_argument("--research", action="store_true", help="로컬 원자료로 후보·신호·손익 재계산 (추가 의존성 필요)")
    parser.add_argument("--inputs", type=Path, help="비공개 입력 파일 경로·SHA-256 JSON")
    parser.add_argument("--output", type=Path, help="새 비공개 출력 디렉터리")
    args = parser.parse_args()
    if args.verify:
        if args.inputs or args.output:
            parser.error("--inputs/--output은 --research에서만 사용합니다.")
        verify()
    else:
        if not args.inputs or not args.output:
            parser.error("--research에는 --inputs와 --output이 필요합니다.")
        from backtest.research import run
        run(args.inputs, args.output)
