"""Evidence-backed manual observations are research-only and never order inputs."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse
from ..common import stamp,iso,write_json,write_csv


def import_snapshot(source,output,*,now):
    source=Path(source);value=json.loads(source.read_text(encoding="utf-8"))
    fields={"collector","collected_at","source_url","market_id","token_id","probability","evidence_path"}
    if set(value)!=fields or not all(value[k] for k in fields-{"probability"}):
        raise ValueError("manual_snapshot_requires_collector_time_source_market_token_original_evidence")
    if stamp(value["collected_at"])>stamp(now):
        raise ValueError("manual_snapshot_future_time")
    if not isinstance(value["probability"],(float,int)) or not 0<=value["probability"]<=1:
        raise ValueError("manual_snapshot_invalid_probability")
    parsed=urlparse(value["source_url"])
    if parsed.scheme!="https" or parsed.hostname not in ("polymarket.com","gamma-api.polymarket.com"):
        raise ValueError("manual_snapshot_official_source_required")
    proof=(source.parent/value["evidence_path"]).resolve()
    if not proof.is_file() or proof.stat().st_size>20_000_000:
        raise ValueError("manual_snapshot_original_evidence_missing_or_oversized")
    record={k:v for k,v in value.items() if k!="evidence_path"}
    record.update(data_kind="HISTORICAL_RESEARCH",execution_mode="MANUAL_SNAPSHOT",
        automatic_orders_allowed=False,received_at=iso(now),provider_timestamp_verified=False,
        data_quality="MANUAL_RESEARCH_ONLY_NOT_CLOB_BOOK",
        evidence_file=proof.name,evidence_sha256=hashlib.sha256(proof.read_bytes()).hexdigest())
    path=Path(output);path.mkdir(parents=True,exist_ok=False)
    write_json(path/"run_manifest.json",record)
    write_csv(path/"political_probabilities.csv",[record],["collected_at","market_id","probability","data_kind"])
    (path/"report.md").write_text("# Manual snapshot\n\n읽기 전용 연구 자료. 자동 주문과 기준확률 소급 복원에 사용할 수 없음.\n",encoding="utf-8")
    return record
