"""Week05 금 프로젝트의 단일 실행 진입점."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "data" / "code"))

if "--trade" in sys.argv:
    sys.argv.remove("--trade")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent / "models" / "code"))
    from week05.trading.run import main
elif "--check-trading" in sys.argv:
    sys.argv.remove("--check-trading")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent / "models" / "code"))
    def main():
        import unittest
        tests = unittest.defaultTestLoader.discover(
            str(Path(__file__).resolve().parent / "tests"), pattern="test_trading.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1
elif "--analyze-profitability" in sys.argv:
    sys.argv.remove("--analyze-profitability")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
    from profitability import main
elif "--check-profitability" in sys.argv:
    sys.argv.remove("--check-profitability")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
    def main():
        import unittest
        tests = unittest.defaultTestLoader.discover(
            str(Path(__file__).resolve().parent / "tests"), pattern="test_profitability.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1
elif "--train-models" in sys.argv:
    sys.argv.remove("--train-models")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "models" / "code"))
    from pipeline import main
elif "--check-models" in sys.argv:
    sys.argv.remove("--check-models")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "models" / "code"))
    def main():
        import unittest
        tests = unittest.defaultTestLoader.discover(
            str(Path(__file__).resolve().parent / "tests"), pattern="test_model_*.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1
elif "--check-history" in sys.argv:
    sys.argv.remove("--check-history")
    def main():
        import unittest
        tests = unittest.defaultTestLoader.discover(
            str(Path(__file__).resolve().parent / "tests"), pattern="test_history.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1
elif "--collect-history" in sys.argv:
    sys.argv.remove("--collect-history")
    from history import main
elif "--analyze-rules" in sys.argv:
    sys.argv.remove("--analyze-rules")
    from rules_study import main
elif "--analyze-liquidity" in sys.argv:
    sys.argv.remove("--analyze-liquidity")
    from liquidity import main
elif "--check-contracts" in sys.argv:
    sys.argv.remove("--check-contracts")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
    from check_contracts import main
else:
    from collect import main

if __name__ == "__main__":
    raise SystemExit(main())
