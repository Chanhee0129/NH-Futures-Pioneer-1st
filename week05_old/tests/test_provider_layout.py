"""Provider layout compatibility without any model or broker network calls."""
import json
from types import SimpleNamespace

import pytest

from week05_old.llm import engine


def configured(monkeypatch, provider):
    monkeypatch.setenv('WEEK05_LLM_PROVIDER',provider)
    monkeypatch.setenv(provider.upper()+'_MODEL','synthetic-model')
    monkeypatch.setenv(provider.upper()+'_API_KEY','synthetic-only')
    return engine.ConfiguredProvider()


def missing(name):
    return ModuleNotFoundError('synthetic missing module',name=name)


def test_original_transport_is_preferred(monkeypatch):
    module=SimpleNamespace()
    calls=[]
    def importer(name):
        calls.append(name)
        return module
    monkeypatch.setattr(engine,'import_module',importer)
    assert engine._transport('riskcollector.llm','week04.trading.riskcollector.llm') is module
    assert calls==['riskcollector.llm']


def test_internal_missing_dependency_is_not_hidden(monkeypatch):
    calls=[]
    def importer(name):
        calls.append(name)
        raise missing('an_internal_dependency')
    monkeypatch.setattr(engine,'import_module',importer)
    with pytest.raises(ModuleNotFoundError) as exc:
        engine._transport('riskcollector.llm','week04.trading.riskcollector.llm')
    assert exc.value.name=='an_internal_dependency'
    assert calls==['riskcollector.llm']


def test_current_archive_openai_layout_routes_payload(monkeypatch):
    from week04.trading.riskcollector import llm
    provider=configured(monkeypatch,'openai')
    calls=[]
    def call(payload,key,timeout):
        calls.append((payload,key,timeout))
        return 200,{'status':'completed','output':[{'content':[{'type':'output_text','text':'synthetic-result'}]}]}
    monkeypatch.setattr(llm,'call_openai',call)
    real_import=engine.import_module
    def importer(name):
        if name=='riskcollector.llm':raise missing('riskcollector')
        return real_import(name)
    monkeypatch.setattr(engine,'import_module',importer)
    assert provider.complete({'as_of':'synthetic'},4)=='synthetic-result'
    payload,key,timeout=calls[0]
    assert json.loads(payload['input'][1]['content'])=={'as_of':'synthetic'}
    assert key=='synthetic-only' and timeout==4 and payload['model']=='synthetic-model'


def test_current_archive_anthropic_interface_routes_payload(monkeypatch):
    from week04.trading.llm_decision import anthropic_provider
    provider=configured(monkeypatch,'anthropic')
    calls=[]
    def complete(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(output={'synthetic':'result'})
    monkeypatch.setattr(anthropic_provider,'complete_messages',complete)
    real_import=engine.import_module
    def importer(name):
        if name=='week04.llm_decision.anthropic_provider':raise missing('week04.llm_decision')
        return real_import(name)
    monkeypatch.setattr(engine,'import_module',importer)
    assert provider.complete({'as_of':'synthetic'},4)=={'synthetic':'result'}
    assert calls[0]['payload']=={'as_of':'synthetic'}
    assert calls[0]['api_key']=='synthetic-only' and calls[0]['timeout']==4
    assert calls[0]['schema'] is engine.SCHEMA and calls[0]['max_output_tokens']==1500


def test_original_anthropic_interface_remains_supported(monkeypatch):
    provider=configured(monkeypatch,'anthropic')
    calls=[]
    def call(payload,key,timeout):
        calls.append((payload,key,timeout))
        return 200,{'synthetic':'body'}
    module=SimpleNamespace(call_anthropic=call,wire_schema=lambda schema:schema,
                           response_text=lambda status,body:json.dumps(body))
    monkeypatch.setattr(engine,'import_module',lambda name:module)
    assert json.loads(provider.complete({'as_of':'synthetic'},4))=={'synthetic':'body'}
    assert calls[0][0]['model']=='synthetic-model' and calls[0][2]==4
