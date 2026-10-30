"""최근 전략의 원본 체결가격 조회. 인증·주문내역 조회만 허용하며 주문·취소는 차단합니다."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import test_api as api
from demo_broker import BrokerError, DemoBroker, PATHS, demo_post, identifier

RESULT_ROOT = Path(__file__).resolve().parents[1] / "results"
ALLOWED_PATHS = frozenset({api.TOKEN_PATH, PATHS["order-history"]})
PUBLIC_FIELDS = (
    "occurs1_ord_no", "occurs1_org_ord_no", "occurs1_sym", "occurs1_trd_div",
    "occurs1_trd_dt", "occurs1_ord_qty", "occurs1_exec_qty", "occurs1_rem_ord_qty",
    "occurs1_cxl_qty", "occurs1_avg_exec_pric", "occurs1_exec_pric",
    "occurs1_exch_exec_no", "occurs1_exch_rcv_tm", "occurs1_exch_exec_tm",
    "occurs1_ord_sts", "occurs1_ord_div_cd",
)


class PrivateLog:
    def __init__(self):
        self.secrets = ()

    def emit(self, *args, **kwargs):
        pass


def read_only_transport(path, payload, authorization=None):
    if path not in ALLOWED_PATHS:
        raise BrokerError("읽기 전용 조회입니다. 주문·취소 경로는 허용하지 않습니다.")
    return demo_post(path, payload, authorization)


def collect(client, summary):
    expected = {identifier(leg["id"]): leg for leg in summary["legs"] if leg.get("id")}
    selected = []
    # 가공된 orders() 대신 원본 행에서 일반 체결가와 평균체결가를 각각 보존합니다.
    for row in client._rows("order-history", {
        "trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0",
    }):
        order_id = identifier(row.get("occurs1_ord_no"))
        if order_id not in expected:
            continue
        if str(row.get("occurs1_sym", "")).strip() != summary["symbol"]:
            continue
        if str(row.get("occurs1_trd_dt", "")).strip() != summary["date"]:
            continue
        leg = expected[order_id]
        if str(row.get("occurs1_trd_div", "")).strip() != {"BUY": "1", "SELL": "2"}[leg["side"]]:
            raise BrokerError("저장된 주문과 조회된 매매방향이 다릅니다.")
        selected.append({"stage": leg["stage"], **{key: row.get(key) for key in PUBLIC_FIELDS}})
    missing = sorted(set(expected) - {identifier(row["occurs1_ord_no"]) for row in selected})
    return {
        "queried_at": datetime.now(api.KST).isoformat(), "symbol": summary["symbol"],
        "date": summary["date"], "rows": selected, "missing_order_ids": missing,
        "orders_sent": client.orders_sent,
        "note": "일반 체결가와 평균체결가를 별도로 보존했습니다. 일반 체결가를 여러 계약의 가중평균가로 임의 대체하지 않습니다.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result-dir", type=Path, help="조회할 전략 결과 폴더. 생략하면 가장 최근 실행")
    args = parser.parse_args(argv)
    try:
        directory = args.result_dir
        if directory is None:
            candidates = sorted(RESULT_ROOT.glob("strategy_*/summary.json"))
            if not candidates:
                raise BrokerError("조회할 전략 실행 기록이 없습니다.")
            directory = candidates[-1].parent
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        client = DemoBroker(PrivateLog(), transport=read_only_transport)
        client.connect()
        report = api.redact(collect(client, summary), client.log.secrets)
        output = directory / ("recovered_order_details_" + datetime.now(api.KST).strftime("%Y%m%d_%H%M%S_%f") + ".json")
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        for row in report["rows"]:
            stage = "진입" if row["stage"] == "entry" else "청산"
            print(f"{stage}: 주문번호 {row['occurs1_ord_no']}, 체결수량 {row['occurs1_exec_qty']}, 일반 체결가 {row['occurs1_exec_pric']}, 평균체결가 {row['occurs1_avg_exec_pric']}")
        if report["missing_order_ids"]:
            print("조회되지 않은 주문번호:", ", ".join(report["missing_order_ids"]))
        print("저장:", output)
        print("신규 주문·취소 요청: 0회")
        return 1 if report["missing_order_ids"] else 0
    except (Exception, KeyboardInterrupt) as exc:
        detail = str(exc) if isinstance(exc, BrokerError) else type(exc).__name__
        print("체결내역 조회 실패:", detail)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
