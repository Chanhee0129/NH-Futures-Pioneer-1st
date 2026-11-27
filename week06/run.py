"""6주차 모의매매, 위험관리 산정, 백테스트의 실행 진입점."""

import argparse
from pathlib import Path
import sys


if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--trade", action="store_true", help="시세 관찰 또는 NH 해외 모의매매")
    modes.add_argument("--calibrate", action="store_true", help="지정한 분석 자료로 시간대별 손익절 배수 산정")
    modes.add_argument("--backtest", action="store_true", help="저장된 시세와 신호로 위험관리 전후 비교")
    if not args or args == ["-h"] or args == ["--help"]:
        parser.print_help()
        return 0

    mode, *options = args
    if mode == "--trade":
        from week06.trading.run import main as run_trade

        return run_trade(options)
    if mode == "--calibrate":
        from week06.analysis.calibrate_risk import main as run_calibration

        return run_calibration(options)
    if mode == "--backtest":
        from week06.analysis.run_backtest import main as run_backtest

        return run_backtest(options)
    parser.error("첫 옵션으로 --trade, --calibrate, --backtest 중 하나를 지정하세요.")


if __name__ == "__main__":
    raise SystemExit(main())
