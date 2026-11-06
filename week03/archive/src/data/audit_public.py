"""Capture only public metadata and status codes; never bypass HTTP restrictions."""
from datetime import datetime,timezone
from ..common import write_json
from .polymarket import Polymarket, selection
from .http import ReadError

def audit(path):
    client=Polymarket()
    result={"checked_at":datetime.now(timezone.utc).isoformat(),"data_kind":"REAL",
        "orders_sent":0,"gamma_status":"NOT VERIFIED","clob_status":"NOT VERIFIED","candidates":[]}
    try:
        response=client.search("senate 2026")
        result["gamma_status"]="VERIFIED_PUBLIC_SEARCH"
        for event in response.get("events",[]):
            if event.get("id")!="32224":
                continue
            for m in event.get("markets",[]):
                if str(m.get("id")) not in ("562793","562794"):
                    continue
                m={**m,"events":m.get("events") or [{"id":event["id"]}]}
                try:
                    selected=selection(m,"Candidate audit only; no market selection committed")
                    result["candidates"].append(selected)
                except ReadError as exc:
                    result["candidates"].append({"market_id":m.get("id"),"error":str(exc)})
        # One metadata/book check; a 451 is terminal, never retried or worked around.
        if result["candidates"] and "token_id" in result["candidates"][0]:
            selected=result["candidates"][0]
            try:
                result["book"]=client.book(selected)
                result["clob_status"]="VERIFIED_READ"
            except ReadError as exc:
                result["clob_status"]="BLOCKED"
                result["blocked_stage"]=str(exc)
    except ReadError as exc:
        result["gamma_status"]="BLOCKED"
        result["blocked_stage"]=str(exc)
    result["market_selection_status"]="NOT SELECTED"
    result["empirical_performance"]="NOT VERIFIED"
    write_json(path,result)
    return result
