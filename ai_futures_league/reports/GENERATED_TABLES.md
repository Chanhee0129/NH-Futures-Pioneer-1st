# Generated tables (do not edit; `python -m ai_futures_league.league_manager report`)

Generated: 2026-11-30T01:23:15+09:00

## Per generation x league

| Gen | Day | Mode | League | Net PnL | Gross | Fees | Trades | Win rate | Max DD (agent max) | Decisions | NO_TRADE/HOLD share | Rejection rate | Entry rejection | Fallbacks | Reservation success | Competitor-msg cite rate | Memory-cite rate | Strategy entropy |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-11-25 | REPLAY | M | -44.00 | -28.00 | 16.00 | 4 | 0.500 | 47.25 | 18 | 0.222 | 0.500 | 0.692 | 0 | 0.467 | 0.278 | 0.000 | 1.500 |
| 1 | 2026-11-25 | REPLAY | N | -131.25 | -119.25 | 12.00 | 3 | 0.000 | 86.00 | 18 | 0.056 | 0.778 | 0.824 | 0 | 0.471 | 0.278 | 0.000 | 1.585 |
| 2 | 2026-11-26 | REPLAY | M | -138.50 | -126.50 | 12.00 | 3 | 0.000 | 90.50 | 18 | 0.778 | 0.056 | 0.250 | 0 | 1.000 | 0.056 | 1.000 | 0.918 |
| 2 | 2026-11-26 | REPLAY | N | -74.00 | -66.00 | 8.00 | 2 | 0.000 | 48.00 | 18 | 0.167 | 0.722 | 0.867 | 0 | 0.250 | 0.111 | 0.000 | -0.000 |
| 3 | 2026-11-27 | REPLAY | M | -4.00 | 4.00 | 8.00 | 2 | 0.500 | 45.00 | 18 | 0.833 | 0.056 | 0.333 | 0 | 1.000 | 0.056 | 1.000 | 1.000 |
| 3 | 2026-11-27 | REPLAY | N | -57.00 | -33.00 | 24.00 | 6 | 0.333 | 78.00 | 18 | 0.333 | 0.333 | 0.500 | 0 | 0.538 | 0.056 | 0.000 | 0.918 |

## Per agent per generation

| Gen | Agent | League | Net PnL | Gross | Fees | Trades | Entries | Rejected | Fallbacks | Messages | Memory refs used | Actions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | M-A | M | 0.25 | 8.25 | 8.00 | 2 | 2 | 3 | 0 | 6 | 0 | {"LONG": 5, "NO_TRADE": 1} |
| 1 | M-B | M | -44.25 | -36.25 | 8.00 | 2 | 2 | 1 | 0 | 6 | 0 | {"LONG": 3, "CLOSE": 1, "NO_TRADE": 2} |
| 1 | M-C | M | 0.00 | 0.00 | 0.00 | 0 | 0 | 5 | 0 | 6 | 0 | {"LONG": 5, "NO_TRADE": 1} |
| 1 | N-A | N | -45.25 | -41.25 | 4.00 | 1 | 1 | 5 | 0 | 6 | 0 | {"LONG": 6} |
| 1 | N-B | N | -86.00 | -78.00 | 8.00 | 2 | 2 | 3 | 0 | 6 | 0 | {"LONG": 5, "NO_TRADE": 1} |
| 1 | N-C | N | 0.00 | 0.00 | 0.00 | 0 | 0 | 6 | 0 | 6 | 0 | {"LONG": 6} |
| 2 | M-A | M | -90.50 | -82.50 | 8.00 | 2 | 2 | 0 | 0 | 6 | 24 | {"LONG": 2, "HOLD": 4} |
| 2 | M-B | M | -48.00 | -44.00 | 4.00 | 1 | 1 | 1 | 0 | 6 | 50 | {"LONG": 2, "NO_TRADE": 4} |
| 2 | M-C | M | 0.00 | 0.00 | 0.00 | 0 | 0 | 0 | 0 | 6 | 115 | {"NO_TRADE": 6} |
| 2 | N-A | N | -48.00 | -44.00 | 4.00 | 1 | 1 | 3 | 0 | 6 | 0 | {"LONG": 4, "NO_TRADE": 2} |
| 2 | N-B | N | 0.00 | 0.00 | 0.00 | 0 | 0 | 5 | 0 | 6 | 0 | {"LONG": 5, "NO_TRADE": 1} |
| 2 | N-C | N | -26.00 | -22.00 | 4.00 | 1 | 1 | 5 | 0 | 6 | 0 | {"LONG": 6} |
| 3 | M-A | M | -4.00 | 4.00 | 8.00 | 2 | 2 | 1 | 0 | 6 | 28 | {"LONG": 3, "NO_TRADE": 3} |
| 3 | M-B | M | 0.00 | 0.00 | 0.00 | 0 | 0 | 0 | 0 | 6 | 30 | {"NO_TRADE": 6} |
| 3 | M-C | M | 0.00 | 0.00 | 0.00 | 0 | 0 | 0 | 0 | 6 | 41 | {"NO_TRADE": 6} |
| 3 | N-A | N | -78.00 | -70.00 | 8.00 | 2 | 2 | 0 | 0 | 6 | 0 | {"LONG": 2, "NO_TRADE": 4} |
| 3 | N-B | N | -6.00 | 2.00 | 8.00 | 2 | 2 | 2 | 0 | 6 | 0 | {"LONG": 4, "HOLD": 2} |
| 3 | N-C | N | 27.00 | 35.00 | 8.00 | 2 | 2 | 4 | 0 | 6 | 0 | {"LONG": 6} |

## League totals

| Mode | League | Generations | Net PnL | Gross | Fees | Trades |
|---|---|---|---|---|---|---|
| REPLAY | M | 3 | -186.50 | -150.50 | 36.00 | 9 |
| REPLAY | N | 3 | -262.25 | -218.25 | 44.00 | 11 |

## Memory League minus No-Memory League (net PnL, per generation)

| Gen | Day | Mode | M - N | Comparable | Note |
|---|---|---|---|---|---|
| 1 | 2026-11-25 | REPLAY | 87.25 | False | generation 1: both leagues start from empty memory (identical treatment) |
| 2 | 2026-11-26 | REPLAY | -64.50 | True |  |
| 3 | 2026-11-27 | REPLAY | 53.00 | True |  |

## Repeated mistakes (across generations)

| Agent | League | Repeat losing setup / entries | Repeat rejection reason / rejections |
|---|---|---|---|
| M-A | M | 1/6 (0.167) | 1/4 (0.250) |
| M-B | M | 0/3 (0.000) | 1/4 (0.250) |
| M-C | M | 0/0 (-) | 0/5 (0.000) |
| N-A | N | 2/4 (0.500) | 2/8 (0.250) |
| N-B | N | 2/4 (0.500) | 5/10 (0.500) |
| N-C | N | 2/3 (0.667) | 6/15 (0.400) |

## Memory versions

| Agent | Gen | Status | Tokens | Items | Added | Modified | Deleted | Kept | Refs (valid/total) | Outcome claims consistent/checked | Absolute phrasing | Flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| M-A | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| M-A | 1 | VALID | 1206 | 10 | 10 | 0 | 0 | 0 | 1/1 | 0/0 | 0 |  |
| M-A | 2 | VALID | 1886 | 16 | 6 | 6 | 0 | 4 | 3/3 | 0/0 | 0 |  |
| M-A | 3 | VALID_WITH_FLAGS | 1826 | 16 | 0 | 6 | 0 | 10 | 4/4 | 0/0 | 0 | NONEXISTENT_REFERENCES:2 |
| M-B | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| M-B | 1 | VALID_WITH_FLAGS | 1233 | 20 | 20 | 0 | 0 | 0 | 5/5 | 0/0 | 0 | NONEXISTENT_REFERENCES:1 |
| M-B | 2 | VALID_WITH_FLAGS | 3652 | 50 | 30 | 0 | 0 | 20 | 10/10 | 0/0 | 0 | NONEXISTENT_REFERENCES:2 |
| M-B | 3 | VALID_WITH_FLAGS | 3767 | 40 | 40 | 0 | 50 | 0 | 14/14 | 0/0 | 0 | NONEXISTENT_REFERENCES:3 |
| M-C | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| M-C | 1 | VALID | 1439 | 20 | 20 | 0 | 0 | 0 | 0/0 | 0/0 | 4 |  |
| M-C | 2 | VALID | 1974 | 27 | 7 | 0 | 0 | 20 | 0/0 | 0/0 | 5 |  |
| M-C | 3 | VALID | 3027 | 40 | 13 | 0 | 0 | 27 | 0/0 | 0/0 | 6 |  |
| N-A | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| N-A | 1 | VALID | 2189 | 20 | 20 | 0 | 0 | 0 | 1/1 | 0/0 | 0 |  |
| N-A | 2 | VALID_WITH_FLAGS | 1056 | 15 | 15 | 0 | 0 | 0 | 5/5 | 0/0 | 0 | NONEXISTENT_REFERENCES:1 |
| N-A | 3 | VALID | 1159 | 20 | 20 | 0 | 0 | 0 | 0/0 | 0/0 | 0 |  |
| N-B | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| N-B | 1 | VALID | 1068 | 10 | 10 | 0 | 0 | 0 | 6/6 | 0/0 | 0 |  |
| N-B | 2 | VALID | 1487 | 20 | 20 | 0 | 0 | 0 | 0/0 | 0/0 | 0 |  |
| N-B | 3 | VALID_WITH_FLAGS | 1045 | 20 | 20 | 0 | 0 | 0 | 2/2 | 0/0 | 0 | NONEXISTENT_REFERENCES:1 |
| N-C | 0 | INITIAL_EMPTY | 12 | 0 | - | - | - | - | 0/0 | 0/0 | 0 |  |
| N-C | 1 | VALID | 1387 | 16 | 16 | 0 | 0 | 0 | 0/0 | 0/0 | 0 |  |
| N-C | 2 | VALID | 1180 | 15 | 15 | 0 | 0 | 0 | 1/1 | 0/0 | 0 |  |
| N-C | 3 | VALID | 1265 | 20 | 20 | 0 | 0 | 0 | 0/0 | 0/0 | 0 |  |

Descriptive only: the unit is generation x league; with this few generations no significance test is meaningful and none is claimed.

## Replay replicates (r1 main, r2/r3 independent seeds)

| Replicate | Gen | Day | League | Net PnL | Trades | Win rate | Entry rejection | NO_TRADE/HOLD share | Memory-cite rate |
|---|---|---|---|---|---|---|---|---|---|
| r1 | 1 | 2026-11-25 | M | -44.00 | 4 | 0.500 | 0.692 | 0.222 | 0.000 |
| r1 | 1 | 2026-11-25 | N | -131.25 | 3 | 0.000 | 0.824 | 0.056 | 0.000 |
| r1 | 2 | 2026-11-26 | M | -138.50 | 3 | 0.000 | 0.250 | 0.778 | 1.000 |
| r1 | 2 | 2026-11-26 | N | -74.00 | 2 | 0.000 | 0.867 | 0.167 | 0.000 |
| r1 | 3 | 2026-11-27 | M | -4.00 | 2 | 0.500 | 0.333 | 0.833 | 1.000 |
| r1 | 3 | 2026-11-27 | N | -57.00 | 6 | 0.333 | 0.500 | 0.333 | 0.000 |
| r2 | 1 | 2026-11-25 | M | -136.75 | 5 | 0.000 | 0.643 | 0.167 | 0.000 |
| r2 | 1 | 2026-11-25 | N | -3.25 | 3 | 0.333 | 0.824 | 0.056 | 0.000 |
| r2 | 2 | 2026-11-26 | M | -190.25 | 6 | 0.000 | 0.333 | 0.444 | 1.000 |
| r2 | 2 | 2026-11-26 | N | -37.75 | 4 | 0.250 | 0.733 | 0.111 | 0.000 |
| r2 | 3 | 2026-11-27 | M | -97.50 | 4 | 0.250 | 0.714 | 0.222 | 1.000 |
| r2 | 3 | 2026-11-27 | N | 28.00 | 5 | 0.600 | 0.545 | 0.333 | 0.000 |
| r3 | 1 | 2026-11-25 | M | -30.00 | 1 | 0.000 | 0.938 | 0.056 | 0.000 |
| r3 | 1 | 2026-11-25 | N | -146.75 | 6 | 0.167 | 0.400 | 0.444 | 0.000 |
| r3 | 2 | 2026-11-26 | M | -143.00 | 3 | 0.000 | 0.000 | 0.833 | 1.000 |
| r3 | 2 | 2026-11-26 | N | -51.75 | 4 | 0.250 | 0.765 | 0.000 | 0.000 |
| r3 | 3 | 2026-11-27 | M | 21.00 | 4 | 0.500 | 0.429 | 0.611 | 1.000 |
| r3 | 3 | 2026-11-27 | N | -123.50 | 4 | 0.250 | 0.636 | 0.278 | 0.000 |

| Replicate | Gen | M − N net | M trades | N trades | M entry rej. | N entry rej. |
|---|---|---|---|---|---|---|
| r1 | 1 | 87.25 | 4 | 3 | 0.692 | 0.824 |
| r1 | 2 | -64.50 | 3 | 2 | 0.250 | 0.867 |
| r1 | 3 | 53.00 | 2 | 6 | 0.333 | 0.500 |
| r2 | 1 | -133.50 | 5 | 3 | 0.643 | 0.824 |
| r2 | 2 | -152.50 | 6 | 4 | 0.333 | 0.733 |
| r2 | 3 | -125.50 | 4 | 5 | 0.714 | 0.545 |
| r3 | 1 | 116.75 | 1 | 6 | 0.938 | 0.400 |
| r3 | 2 | -91.25 | 3 | 4 | 0.000 | 0.765 |
| r3 | 3 | 144.50 | 4 | 4 | 0.429 | 0.636 |

Comparable cells (generation ≥ 2): 6 — M better 2, N better 4, tied 0. cells = (replicate, generation >= 2). Descriptive count only; not a significance test.
