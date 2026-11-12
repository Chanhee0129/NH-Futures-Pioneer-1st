"""Two-leg order scenarios named in the week04 checklist that had no dedicated test:
only the second leg fills, and a normal hedged round trip ends flat. No network."""
from datetime import timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_execution import setup  # noqa: E402,F401  (pytest fixture)


def net_position(broker):
    return {row["symbol"]: row["quantity"] * (1 if row["side"] == "BUY" else -1) for row in broker.positions()}


def test_normal_two_leg_fill_then_exit_ends_flat(setup):  # noqa: F811
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    state = executor.summary()
    assert executor.phase == "OPEN" and state["position_active"] and not state["recovery_required"]
    entry = {(symbol, side): quantity for symbol, side, quantity in broker.send_calls}
    assert entry == {(leg["symbol"], leg["side"]): leg["quantity"] for leg in candidate["legs"]}
    assert set(net_position(broker)) == {leg["symbol"] for leg in candidate["legs"]}
    executor.force_exit("test_exit")
    for _ in range(3):
        executor.step(row)
    assert executor.phase == "CLOSED" and executor.flat_verified
    assert net_position(broker) == {}
    assert len(broker.send_calls) == 4          # two entries, two exits, nothing repeated


def test_only_second_leg_filled_is_unwound_without_new_entry(setup):  # noqa: F811
    executor, broker, candidate, clock, row = setup(behaviors=["pending", "fill", "fill"])
    first, second = candidate["legs"]
    executor.enter(candidate)
    assert net_position(broker) == {second["symbol"]: second["quantity"] * (1 if second["side"] == "BUY" else -1)}
    clock[0] += timedelta(seconds=11)           # past the allowed unhedged time
    for _ in range(4):
        executor.step()
    assert broker.cancel_calls == ["1"]         # the resting first leg is cancelled, not chased
    assert executor.phase == "CLOSED" and executor.flat_verified
    assert net_position(broker) == {}
    sends = broker.send_calls
    assert sends[:2] == [(first["symbol"], first["side"], first["quantity"]),
                         (second["symbol"], second["side"], second["quantity"])]
    assert sends[2:] == [(second["symbol"], "SELL" if second["side"] == "BUY" else "BUY", second["quantity"])]
