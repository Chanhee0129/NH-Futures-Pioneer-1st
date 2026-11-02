"""Public NH master evidence, not account/session/order validation."""
import gzip
import hashlib
import json
from datetime import datetime, timezone
from urllib import request
from pathlib import Path
from .http import NoRedirect, ReadError
from ..instruments import SPECS

URL="https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz"
FIELDS=("code","VenderCode","ExchName","enam","name","exch","type","sect","pind","trdf",
        "tsiz","adjv","lmon","lmon_my","comd","yymm","yymm1","prev","tval","subExch")

def parse_master(data, symbols=('MES','MNQ')):
    result=[]
    for line in data.decode("utf-8").splitlines():
        parts=line.split(";")
        if len(parts)!=len(FIELDS):
            raise ReadError("master_schema_field_count")
        row=dict(zip(FIELDS,parts))
        if row["comd"] in symbols and row["yymm"]=="202612" and row["type"]=="F":
            result.append(row)
    if len(result)!=len(symbols) or {r["comd"] for r in result}!=set(symbols):
        raise ReadError("master_contracts_not_unique")
    for row in result:
        expected=SPECS[row['comd']]
        if float(row["tsiz"])!=expected['tick'] or float(row["tval"])!=expected['tick_value'] or row["ExchName"]!="FCME":
            raise ReadError("master_contract_spec_mismatch")
    return result

def fetch_master(symbols=('MES','MNQ')):
    opener=request.build_opener(NoRedirect())
    with opener.open(URL,timeout=15) as response:
        compressed=response.read(10_000_001)
        if len(compressed)>10_000_000:
            raise ReadError("master_too_large")
        last_modified=response.headers.get("Last-Modified")
    raw=gzip.decompress(compressed)
    if len(raw)>30_000_000:
        raise ReadError("decompressed_master_too_large")
    rows=parse_master(raw,symbols)
    return {"source":URL,"retrieved_at":datetime.now(timezone.utc).isoformat(),"data_kind":"REAL",
        "sha256":hashlib.sha256(raw).hexdigest(),"last_modified":last_modified,
        "fields":list(FIELDS),"selected_rows":rows,
        "mapping_status":"VERIFIED_IN_PUBLIC_MASTER","session_status":"NOT VERIFIED",
        "demo_order_status":"NOT VERIFIED","note":"Master trdf is not a live broker order permission."}
