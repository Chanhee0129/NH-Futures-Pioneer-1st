from pathlib import Path
import pytest
from week05_old.data.feasibility.common import DemoClient,redact
from week05_old.execution.nh import NHBroker
from week05_old.tests.fixtures import *
from unittest.mock import Mock


def test_readonly_collector_cannot_send_orders(tmp_path):
    c=DemoClient(tmp_path)
    with pytest.raises(ValueError,match='allowlist'):c.call('/trade/v1/overseas/order',{})


def test_known_secrets_and_account_fields_redacted():
    r=redact({'access_token':'secret-value','ac_no':'private-account','note':'secret-value'},('secret-value',))
    assert all(v=='<REDACTED>' for v in r.values())


def test_unknown_order_token_failure_never_auth_retries_write():
    client=Mock();client.last=0;client.token='synthetic-only';client.session.post.return_value.status_code=401
    broker=NHBroker(client,{'environment':'DEMO','host':'https://apidemo.futures.co.kr','enabled':True,
        'explicit_demo_approval':True,'instrument_verified':True,'fees_verified':True,'symbol':I.symbol})
    with pytest.raises(RuntimeError,match='UNKNOWN'):broker._write({'sym':I.symbol})
    assert client.session.post.call_count==1
    client.authenticate.assert_not_called()


def test_explicit_approval_required_for_write():
    client=Mock();b=NHBroker(client,{'environment':'DEMO','host':'https://apidemo.futures.co.kr'})
    with pytest.raises(ValueError,match='APPROVAL'):b._write({'sym':I.symbol})
    client.session.post.assert_not_called()


def test_invalid_direction_and_contract_spec_are_rejected():
    from dataclasses import replace
    with pytest.raises(ValueError,match='STRATEGY_DIRECTION'):replace(candidate(),side='SELL_UNKNOWN')
    with pytest.raises(ValueError,match='CONTRACT_SPECIFICATION'):replace(I,tick_value=6.25)
