"""Unauthenticated Gamma discovery and CLOB order-book reads; no trading methods."""
import json
from datetime import datetime, timezone
from urllib.parse import urlencode
from pathlib import Path
from ..common import digest, iso, stamp, write_json, finite
from .http import PublicHTTP, ReadError

GAMMA="https://gamma-api.polymarket.com"
CLOB="https://clob.polymarket.com"

def array(value):
    return json.loads(value) if isinstance(value,str) else value

def selection(market, rationale):
    if market.get('version') == 'v2':
        raise ReadError('v2_position_ids_not_supported_by_ctf_token_collector')
    labels=array(market.get("outcomes",[]))
    tokens=array(market.get("clobTokenIds",[]))
    if len(labels)!=2 or set(labels)!={"Yes","No"} or len(tokens)!=2:
        raise ReadError("not_an_explicit_binary_yes_no_market")
    question=market.get("question","")
    if "senate" not in question.lower() or "2026" not in question or "control" not in question.lower():
        raise ReadError("not_2026_senate_control")
    if market.get("active") is not True or market.get("closed") is not False or market.get("acceptingOrders") is not True:
        raise ReadError("market_not_accepting_orders")
    events=market.get("events",[])
    if not events or not market.get("description") or not rationale:
        raise ReadError("missing_event_or_resolution_or_rationale")
    return {"event_id":str(events[0]["id"]),"market_id":str(market["id"]),
        "question":question,"outcome":"Yes","token_id":str(tokens[labels.index("Yes")]),
        "condition_id":market.get("conditionId"),"resolution_criteria":market["description"],
        "resolution_source":market.get("resolutionSource"),"slug":market.get("slug"),
        "active":market["active"],"closed":market["closed"],
        "accepting_orders":market["acceptingOrders"],"liquidity":market.get("liquidity"),
        "volume":market.get("volume"),"market_selection_rationale":rationale,
        "selected_at":datetime.now(timezone.utc).isoformat(),
        "data_source":"Gamma API","data_kind":"REAL","status":"METADATA_VERIFIED"}

def freeze_selection(path, value):
    path=Path(path)
    payload={**value,"selection_hash":digest(value)}
    with path.open("x",encoding="utf-8",newline='\n') as f:
        json.dump(payload,f,ensure_ascii=False,indent=2)
        f.write("\n")

def load_selection(path):
    result=json.loads(Path(path).read_text(encoding="utf-8"))
    check=dict(result)
    expected=check.pop("selection_hash")
    if digest(check)!=expected:
        raise ReadError("selection_hash_mismatch")
    return result

class Polymarket:
    def __init__(self,http=None):
        self.http=http or PublicHTTP()

    def search(self,query="senate 2026"):
        return self.http.get(GAMMA+"/public-search?"+urlencode({"q":query}))

    def market(self,market_id):
        rows=self.http.get(GAMMA+"/markets?"+urlencode({"id":str(market_id)}))
        exact=[r for r in rows if str(r.get("id"))==str(market_id)]
        if len(exact)!=1:
            raise ReadError("market_id_not_unique")
        return exact[0]

    def book(self,selected):
        meta=self.market(selected["market_id"])
        checked=selection(meta,selected["market_selection_rationale"])
        for key in ("event_id","market_id","token_id","outcome","question","condition_id","resolution_criteria"):
            if checked[key]!=selected[key]:
                raise ReadError("market_definition_changed")
        book=self.http.get(CLOB+"/book?"+urlencode({"token_id":selected["token_id"]}))
        received=datetime.now(timezone.utc)
        if str(book.get("asset_id"))!=selected["token_id"]:
            raise ReadError("book_token_mismatch")
        if selected.get("condition_id") and book.get("market")!=selected["condition_id"]:
            raise ReadError("book_condition_mismatch")
        bids=[float(x["price"]) for x in book.get("bids",[]) if finite(x.get("size")) and float(x["size"])>0]
        asks=[float(x["price"]) for x in book.get("asks",[]) if finite(x.get("size")) and float(x["size"])>0]
        bid,ask=max(bids,default=None),min(asks,default=None)
        provider=book.get("timestamp")
        observed=datetime.fromtimestamp(float(provider)/1000,timezone.utc) if provider else received
        result={"id":digest([selected["token_id"],provider,book.get("hash"),iso(received)]),
            "kind":"probability","market_id":selected["market_id"],"token_id":selected["token_id"],
            "outcome":"Yes","bid":bid,"ask":ask,
            "midpoint":(bid+ask)/2 if bid is not None and ask is not None else None,
            "spread":ask-bid if bid is not None and ask is not None else None,
            "provider_timestamp":provider,"observed_at":iso(observed),"received_at":iso(received),
            "provider_timestamp_present":provider is not None,
            "active":checked["active"],"closed":checked["closed"],"accepting_orders":checked["accepting_orders"],
            "source":"Polymarket CLOB /book","data_kind":"REAL",
            "selection_hash":selected.get("selection_hash"),"raw_book":book}
        # Book snapshots may repeat a hash; collector preserves them but signals deduplicate
        # provider updates by timestamp/hash separately from observation receipt.
        result["update_id"]=digest([selected["token_id"],provider,book.get("hash")])
        return result

    def history(self,selected,start,end):
        # No historical bid/ask or local availability timestamps: research-only.
        return {"status":"THEORETICAL_ONLY_NO_HISTORICAL_BOOK_OR_RECEIVE_TIME",
                "data":self.http.get(CLOB+"/prices-history?"+urlencode({
                    "market":selected["token_id"],"startTs":int(stamp(start).timestamp()),
                    "endTs":int(stamp(end).timestamp()),"fidelity":1}))}
