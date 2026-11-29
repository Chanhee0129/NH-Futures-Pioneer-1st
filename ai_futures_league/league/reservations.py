"""Product reservation (experiment-internal competitive resource rule), identical in both leagues.

* Within one league, a product can carry a NEW position for only one agent at a time ("holder").
* An entry request implicitly asks for the product. An explicit `reservation_request` (without an entry) holds
  the product for `ttl_rounds` rounds; it is kept only if that agent actually executes an entry before expiry.
* Simultaneous requests are ordered by a seeded shuffle of the league's agents per (league, generation, round)
  - never by LLM response speed (all decisions of a round are collected before resolution).
* An agent whose reservations expire unused `max_unused_per_day` times cannot reserve for the rest of the generation.
* A product is released when the position closes, the entry order expires, or the reservation expires.
"""
from __future__ import annotations

import hashlib
import random


class ReservationBook:
    def __init__(self, league: str, agents: list[str], cfg: dict, generation: int):
        self.league, self.agents, self.cfg, self.generation = league, list(agents), cfg["reservation"], generation
        self.holders: dict[str, str] = {}             # product -> agent with position/pending entry
        self.reserved: dict[str, dict] = {}           # product -> {"agent", "expires_round"}
        self.unused: dict[str, int] = {a: 0 for a in agents}
        self.banned: set[str] = set()
        self.events: list[dict] = []

    def priority(self, round_index: int) -> list[str]:
        seed = int(hashlib.sha256(f"{self.league}|{self.generation}|{round_index}".encode()).hexdigest()[:8], 16)
        order = sorted(self.agents)
        random.Random(seed).shuffle(order)
        return order

    def owner(self, product: str) -> str | None:
        if product in self.holders:
            return self.holders[product]
        r = self.reserved.get(product)
        return r["agent"] if r else None

    def expire(self, round_index: int):
        for prod, r in list(self.reserved.items()):
            if r["expires_round"] < round_index:
                del self.reserved[prod]
                self.unused[r["agent"]] += 1
                ev = {"type": "RESERVATION_EXPIRED_UNUSED", "product": prod, "agent": r["agent"], "round": round_index}
                if self.unused[r["agent"]] >= self.cfg["max_unused_per_day"]:
                    self.banned.add(r["agent"])
                    ev["banned"] = True
                self.events.append(ev)

    def resolve(self, round_index: int, requests: dict[str, dict]) -> dict[str, dict]:
        """requests: agent -> {"entry_product": str|None, "reserve_product": str|None}.
        Returns agent -> {"entry": "GRANTED"|"DENIED:<owner>"|None, "reserve": ...}."""
        self.expire(round_index)
        out: dict[str, dict] = {}
        for agent in self.priority(round_index):
            req = requests.get(agent) or {}
            res = {"entry": None, "reserve": None, "priority_rank": self.priority(round_index).index(agent) + 1}
            ep = req.get("entry_product")
            if ep:
                own = self.owner(ep)
                if own in (None, agent):
                    self.holders[ep] = agent
                    if self.reserved.get(ep, {}).get("agent") == agent:
                        del self.reserved[ep]          # reservation converted into a real entry
                    res["entry"] = "GRANTED"
                else:
                    res["entry"] = f"DENIED:{own}"
            rp = req.get("reserve_product")
            if rp and rp != ep:
                if agent in self.banned:
                    res["reserve"] = "DENIED:BANNED"
                elif any(r["agent"] == agent for r in self.reserved.values()):
                    res["reserve"] = "DENIED:ONE_RESERVATION_AT_A_TIME"
                elif self.owner(rp) is None:
                    self.reserved[rp] = {"agent": agent, "expires_round": round_index + self.cfg["ttl_rounds"]}
                    res["reserve"] = "GRANTED"
                else:
                    res["reserve"] = f"DENIED:{self.owner(rp)}"
            if ep or rp:
                self.events.append({"type": "RESERVATION_RESOLVE", "agent": agent, "round": round_index, **res,
                                    "entry_product": ep, "reserve_product": rp})
            out[agent] = res
        return out

    def release(self, product: str, agent: str, reason: str):
        if self.holders.get(product) == agent:
            del self.holders[product]
            self.events.append({"type": "RELEASED", "product": product, "agent": agent, "reason": reason})

    def state(self) -> dict:
        return {"holders": dict(self.holders), "reserved": {k: dict(v) for k, v in self.reserved.items()},
                "unused": dict(self.unused), "banned": sorted(self.banned)}
