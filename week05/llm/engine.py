from __future__ import annotations
from dataclasses import asdict
from datetime import timedelta
from importlib import import_module
import json
import os
from pathlib import Path
import queue
import threading
import time
import jsonschema
from week05.models import instant

SCHEMA=json.loads(Path(__file__).with_name('decision.schema.json').read_text(encoding='utf-8'))
SYSTEM='''You control the trading action. Select ENTER_LONG, ENTER_SHORT, HOLD, EXIT or NO_TRADE.
Use only the structured as_of input and its evidence references. Quant candidates are evidence,
not commands. Choose NO_TRADE when evidence or validated edge is insufficient. Risk limits cannot
be overridden. A direction with no validated policy is blocked, never replaced by the quant side.
Return JSON only. reason must be one of the supplied allowed_reasons (short, auditable reason code).
Do not invent news, market values, references or retrospective knowledge. No chain of thought.'''


def context(event,features,quote,portfolio,candidates,evidence,as_of):
    as_of=instant(as_of)
    if features.decision_time>as_of or not quote.valid(as_of):
        raise ValueError('STALE_OR_FUTURE_CONTEXT')
    if event.schedule_available_at is None or event.schedule_available_at>as_of:
        raise ValueError('SCHEDULE_UNAVAILABLE')
    for item in evidence.values():
        if instant(item['available_at'])>as_of:
            raise ValueError('LOOKAHEAD_EVIDENCE')
    actual_available=(event.first_release_verified and not event.revised and event.available_at is not None and event.available_at<=as_of)
    consensus_available=(event.consensus_available_at is not None and event.consensus_available_at<event.event_time and event.consensus_available_at<=as_of)
    surprise=None
    try: surprise=event.surprise(as_of)
    except ValueError: pass
    reasons=['INSUFFICIENT_EDGE','UNCERTAIN']
    reasons += [c.strategy.upper()+'_CONFIRMED' for c in candidates]
    if portfolio.get('position',0): reasons += ['POSITION_VALID','THESIS_INVALIDATED']
    f=asdict(features); f['decision_time']=instant(f['decision_time']).isoformat()
    return {'as_of':as_of.isoformat(),'event_id':event.event_id,
            'event':{'name':event.kind,'event_time':event.event_time.isoformat(),'period':event.period,
                     'actual':event.actual if actual_available else None,'previous':event.previous if actual_available else None,
                     'consensus':event.consensus if consensus_available else None,'surprise':surprise,
                     'simultaneous':list(event.simultaneous),'source':event.source,
                     'published_at':event.published_at.isoformat() if event.published_at else None,
                     'received_at':event.received_at.isoformat() if event.received_at else None},
            'market':{**f,'bid':quote.bid,'ask':quote.ask,'symbol':quote.symbol},
            'portfolio':{k:portfolio.get(k) for k in ('position','unrealized_usd','order_status','remaining_risk_usd','entries_today','entry_cutoff')},
            'candidates':[{**asdict(c),'signal_time':c.signal_time.isoformat()} for c in candidates],
            'evidence':evidence,'allowed_reasons':sorted(set(reasons))}


def validate(value,packet,received_at,timeout=10):
    if isinstance(value,str):
        def reject_constant(_): raise ValueError('NONFINITE_JSON')
        def unique(pairs):
            result={}
            for k,v in pairs:
                if k in result:raise ValueError('DUPLICATE_JSON_KEY')
                result[k]=v
            return result
        value=json.loads(value,parse_constant=reject_constant,object_pairs_hook=unique)
    # Also validate in-memory providers, where JSON parsing is bypassed.
    json.dumps(value,allow_nan=False)
    jsonschema.Draft202012Validator(SCHEMA,format_checker=jsonschema.FormatChecker()).validate(value)
    start=instant(packet['as_of']); received=instant(received_at); decision=instant(value['decision_time'])
    if not start<=decision<=received or not 0<=(received-start).total_seconds()<=timeout:
        raise ValueError('EXPIRED_MODEL_DECISION')
    if value['event_id']!=packet['event_id'] or value['reason'] not in packet['allowed_reasons']:
        raise ValueError('UNSUPPORTED_MODEL_CLAIM')
    if any(ref not in packet['evidence'] or instant(packet['evidence'][ref]['available_at'])>start for ref in value['evidence_refs']):
        raise ValueError('UNKNOWN_OR_FUTURE_EVIDENCE')
    action=value['action']; position=packet['portfolio']['position'] or 0
    expected={'ENTER_LONG':'LONG','ENTER_SHORT':'SHORT'}
    if action in expected:
        if position or value['side']!=expected[action] or value['quantity']!=1 or value['expected_holding_minutes']==0 or value['strategy_type']=='none':
            raise ValueError('INCONSISTENT_ENTRY')
    elif action=='EXIT':
        if not position or value['quantity']!=abs(position) or value['side']!=('LONG' if position>0 else 'SHORT'):
            raise ValueError('INCONSISTENT_EXIT')
    else:
        if value['quantity']!=0 or (action=='HOLD' and not position) or (action=='NO_TRADE' and position):
            raise ValueError('INCONSISTENT_NON_ORDER')
    return value


class DecisionEngine:
    def __init__(self,provider,timeout=10,clock=None):
        from datetime import datetime, timezone
        self.provider=provider; self.timeout=timeout; self.clock=clock or (lambda:datetime.now(timezone.utc))

    def decide(self,packet):
        # Daemon thread contains model I/O only. A late completion has no order authority.
        result=queue.Queue(maxsize=1)
        def worker():
            try: result.put((True,self.provider.complete(packet,self.timeout)))
            except Exception as exc: result.put((False,type(exc).__name__))
        thread=threading.Thread(target=worker,daemon=True); thread.start()
        try: ok,value=result.get(timeout=self.timeout)
        except queue.Empty: return None,'LLM_TIMEOUT'
        if not ok:return None,'LLM_PROVIDER_FAILURE'
        try:return validate(value,packet,self.clock(),self.timeout),'VALID'
        except (ValueError,TypeError,KeyError,jsonschema.ValidationError):return None,'LLM_INVALID_RESPONSE'


def _transport(original, archived):
    """Support both repository layouts without hiding broken dependencies."""
    try:
        return import_module(original)
    except ModuleNotFoundError as exc:
        parts=original.split('.')
        missing_path={'.'.join(parts[:i]) for i in range(1,len(parts)+1)}
        if exc.name not in missing_path:
            raise
    return import_module(archived)


def _clean_cli_env():
    # A parent Claude Code host injects its own session variables; the child CLI must use the
    # user's own CLI login instead, so host-session variables are dropped (no values are logged).
    return {k:v for k,v in os.environ.items()
            if not (k.startswith('CLAUDE_CODE_') or k in ('CLAUDECODE','CLAUDE_PID','ANTHROPIC_BASE_URL'))}


class ClaudeCliProvider:
    """Real model call through the local ``claude`` CLI (print mode, no tools, schema-validated).

    WEEK05_LLM_PROVIDER=claude_cli, CLAUDE_CLI_MODEL=<model id or alias>. No fallback model:
    an authentication or transport failure becomes LLM_PROVIDER_FAILURE (no new entry).
    """
    calls=0

    def __init__(self,model=None,runner=None,executable='claude'):
        self.provider='claude_cli'
        self.model=model or os.getenv('CLAUDE_CLI_MODEL')
        if not self.model:raise ValueError('LLM_NOT_CONFIGURED')
        self.runner=runner; self.executable=executable

    def command(self):
        return [self.executable,'-p','--output-format','json','--model',self.model,'--tools','',
                '--no-session-persistence','--disable-slash-commands','--strict-mcp-config',
                '--system-prompt',SYSTEM,'--json-schema',json.dumps(SCHEMA,separators=(',',':'))]

    def complete(self,packet,timeout):
        import subprocess, tempfile
        content=json.dumps(packet,ensure_ascii=False,allow_nan=False)
        type(self).calls+=1
        run=self.runner or subprocess.run
        with tempfile.TemporaryDirectory(prefix='week05-llm-') as cwd:
            proc=run(self.command(),input=content,capture_output=True,text=True,encoding='utf-8',
                     timeout=timeout,cwd=cwd,env=_clean_cli_env())
        if proc.returncode!=0 and not proc.stdout:raise ValueError('MODEL_UNAVAILABLE')
        body=json.loads(proc.stdout)
        if body.get('is_error') or body.get('subtype')!='success':raise ValueError('MODEL_UNAVAILABLE')
        out=body.get('structured_output')
        if out is None:out=body.get('result','')
        return out


class ConfiguredProvider:
    """Reuse existing provider transports; explicit model and credential, no fallback."""
    def __new__(cls,*a,**k):
        if os.getenv('WEEK05_LLM_PROVIDER')=='claude_cli':
            return ClaudeCliProvider()
        return super().__new__(cls)

    def __init__(self):
        self.provider=os.getenv('WEEK05_LLM_PROVIDER','openai')
        if self.provider not in ('openai','anthropic'):raise ValueError('UNSUPPORTED_PROVIDER')
        prefix=self.provider.upper()
        self.model=os.getenv(prefix+'_MODEL'); self.key=os.getenv(prefix+'_API_KEY')
        if not self.model or not self.key:raise ValueError('LLM_NOT_CONFIGURED')

    def complete(self,packet,timeout):
        content=json.dumps(packet,ensure_ascii=False,allow_nan=False)
        if self.provider=='anthropic':
            transport=_transport('week04.llm_decision.anthropic_provider',
                                 'week04.trading.llm_decision.anthropic_provider')
            if hasattr(transport,'call_anthropic'):
                status,body=transport.call_anthropic({'model':self.model,'max_tokens':1500,'system':SYSTEM,
                  'messages':[{'role':'user','content':content}],
                  'output_config':{'format':{'type':'json_schema','schema':transport.wire_schema(SCHEMA)}}},self.key,timeout=timeout)
                return transport.response_text(status,body)
            return transport.complete_messages(api_key=self.key,system=SYSTEM,payload=packet,schema=SCHEMA,
                       model=self.model,timeout=timeout,max_output_tokens=1500).output
        transport=_transport('riskcollector.llm','week04.trading.riskcollector.llm')
        status,body=transport.call_openai({'model':self.model,'store':False,'max_output_tokens':1500,
            'input':[{'role':'system','content':SYSTEM},{'role':'user','content':content}],
            'text':{'format':{'type':'json_schema','name':'macro_decision','strict':True,'schema':SCHEMA}}},self.key,timeout=timeout)
        if status!=200 or body.get('status')!='completed':raise ValueError('MODEL_UNAVAILABLE')
        return ''.join(p['text'] for item in body.get('output',[]) for p in item.get('content',[]) if p.get('type')=='output_text')
