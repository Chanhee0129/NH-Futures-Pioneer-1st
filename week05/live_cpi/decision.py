"""The model owns the action; deterministic policy/risk can veto it, never replace it."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import uuid
import jsonschema
from week05.models import instant
from week05.live_cpi.sources import now, canonical, append, write_json

SCHEMA = {'type':'object', 'additionalProperties':False, 'properties':{
    'action':{'type':'string','enum':['LONG','SHORT','WAIT','EXIT']},
    'strategy_type':{'type':'string','enum':['continuation','reversal','none']},
    'confidence':{'type':'number','minimum':0,'maximum':1},
    'reason_code':{'type':'string','enum':['INSUFFICIENT_EDGE','UNCERTAIN','CONTINUATION_CONFIRMED','REVERSAL_CONFIRMED','THESIS_INVALIDATED','POSITION_VALID']},
    'economic_channel':{'type':'string','enum':['POLICY_REPRICING','ENERGY_GROWTH_TRADEOFF','INSUFFICIENT_RELEASE_INFORMATION']},
    'counterevidence':{'type':'array','items':{'type':'string','enum':['CORE_HEADLINE_DIVERGENCE','SIMULTANEOUS_RELEASES','ENERGY_SUPPLY_EFFECT','PRICE_RESPONSE_UNCONFIRMED','COST_OR_LIQUIDITY','NO_VALIDATED_OOS_EDGE','ACTUAL_NOT_AVAILABLE']},'minItems':1},
    'evidence_refs':{'type':'array','items':{'type':'string'},'minItems':1}},
    'required':['action','strategy_type','confidence','reason_code','economic_channel','counterevidence','evidence_refs']}
SYSTEM = '''You own the action in a real-time event strategy whose ONLY broker is a local fake broker.
Quant candidates are inputs, not commands. Decide LONG, SHORT, WAIT or EXIT using only this frozen,
timestamped structured packet. No tools. Actual before publication is null, never infer it.
Higher CPI does not mechanically mean long GBP: policy repricing, core/headline divergence,
energy supply/growth tradeoffs and simultaneous releases can conflict. Use a BoE rate only if
provided in timestamped evidence. No market-implied path is supplied; do not invent one.
Economic channel describes a hypothesis.
WAIT if released values, market evidence or validated net edge is missing. EXIT only if a
position exists. Choose a candidate strategy only if supported; risk and data gates remain binding.
Return the exact schema, short verifiable reason codes, no private chain of thought.'''


def validate_analysis(value, packet):
    if isinstance(value, str):
        def unique(pairs):
            out={}
            for k,v in pairs:
                if k in out: raise ValueError('DUPLICATE_MODEL_KEY')
                out[k]=v
            return out
        value=json.loads(value, object_pairs_hook=unique)
    json.dumps(value, allow_nan=False)
    jsonschema.validate(value, SCHEMA)
    for ref in value['evidence_refs']:
        if ref not in packet['evidence'] or instant(packet['evidence'][ref]['available_at']) > instant(packet['as_of']):
            raise ValueError('UNKNOWN_OR_FUTURE_MODEL_EVIDENCE')
    if value['reason_code'] not in packet['allowed_reasons']: raise ValueError('UNSUPPORTED_REASON')
    if value['action']=='EXIT' and not packet['portfolio']['position']: raise ValueError('EXIT_WITHOUT_POSITION')
    if value['action'] in ('LONG','SHORT') and (value['strategy_type']=='none' or packet['portfolio']['position']):
        raise ValueError('INVALID_MODEL_ENTRY')
    return value


class LiveModel:
    """Reuse authenticated text-only Codex transport; task is a decision, with no external tools."""
    def __init__(self, root, timeout=40):
        self.root=Path(root); self.timeout=timeout

    def evaluate(self, packet):
        from riskcollector.codex_provider import prepare_request, call_codex
        started=now(); call_id=uuid.uuid4().hex
        result={'call_id':call_id,'started_at':started.isoformat(),'input':packet,
                'input_sha256':hashlib.sha256(canonical(packet)).hexdigest(),'real_model_call':True}
        try:
            schema=json.loads(json.dumps(SCHEMA))
            schema['properties']['evidence_refs']['items']['enum']=list(packet['evidence'])
            payload=prepare_request([{'role':'system','content':SYSTEM},{'role':'user','content':json.dumps(packet)}],
                                    schema, {}, self.root/'runtime'/'model', timeout=self.timeout)
            # The legacy transport's default task text is replaced before any model call.
            payload['cli']['stdin']=json.dumps({'task':SYSTEM+' evidence_refs must be exact keys of input.evidence, never JSON paths.',
                                               'allowed_evidence_refs':list(packet['evidence']),'input':packet}, ensure_ascii=False)
            response=call_codex(payload); received=now()
            write_json(self.root/'runtime'/'model'/(call_id+'-response.json'),response)
            result.update(received_at=received.isoformat(), status=response['status'],
                          transport_status=response['status'],
                          provider='codex_cli', model_requested=response.get('model_requested'),
                          model_identity_basis=response.get('model_identity_basis'), usage=response.get('usage'))
            if response['status']!='completed': raise ValueError('LLM_'+response['status'].upper())
            if (received-instant(packet['as_of'])).total_seconds()>self.timeout: raise ValueError('LLM_EXPIRED')
            result['analysis']=validate_analysis(response['final_text'],packet); result['status']='VALID'
        except Exception as exc:
            result.update(status='LLM_FAILED_NO_ENTRY',error_type=type(exc).__name__,received_at=now().isoformat())
        write_json(self.root/'results'/'model_calls'/(call_id+'.json'), result)
        return result


class CompletedDecision:
    """Bridge a validated model action into the existing TradingEngine, on its owner thread."""
    def __init__(self, result, clock=now): self.result=result; self.clock=clock
    def decide(self, packet):
        r=self.result
        if r['status']!='VALID': return None,'LLM_FAILED_NO_ENTRY'
        if r['input_sha256'] != hashlib.sha256(canonical(packet)).hexdigest(): return None,'MODEL_PACKET_MISMATCH'
        if (self.clock()-instant(packet['as_of'])).total_seconds()>40: return None,'LLM_EXPIRED'
        a=r['analysis']; action=a['action']; position=packet['portfolio']['position']
        mapped={'LONG':'ENTER_LONG','SHORT':'ENTER_SHORT','WAIT':'HOLD' if position else 'NO_TRADE','EXIT':'EXIT'}[action]
        side=action if action in ('LONG','SHORT') else ('LONG' if position>0 else 'SHORT') if action=='EXIT' else 'FLAT'
        return {'event_id':packet['event_id'],'decision_id':r['call_id'],'decision_time':r['received_at'],
                'action':mapped,'side':side,'quantity':abs(position) if action=='EXIT' else 1 if action in ('LONG','SHORT') else 0,
                'strategy_type':a['strategy_type'],'expected_holding_minutes':15 if action in ('LONG','SHORT') else 0,
                'confidence':a['confidence'],'reason':a['reason_code'],'evidence_refs':a['evidence_refs'],
                'invalidation_conditions':['STOP','TIME_LIMIT','STALE_DATA','RISK_LIMIT']},'VALID'


class FakeBroker:
    """No NH client, no network methods. Fills require a later, fresh executable quote."""
    synthetic=False  # Real-time replay must NOT accept synthetic EdgeEvidence.
    def __init__(self, path, clock=now):
        self.path=Path(path); self.clock=clock; self.quote=None
        self.data=json.loads(self.path.read_text()) if self.path.exists() else {'position':0,'orders':{}}
    def current_quote(self): return self.quote
    def snapshot(self, symbol, owned_order=None): return {'position':self.data['position'],'foreign_orders':False}
    def submit(self,symbol,side,quantity,price,decision_id):
        if decision_id in self.data['orders']: raise ValueError('DUPLICATE_FAKE_ORDER')
        self.data['orders'][decision_id]={'symbol':symbol,'side':side,'quantity':quantity,'limit':price,
            'submitted_at':self.clock().isoformat(),'status':'ACCEPTED','filled':0,'remaining':quantity,'average_price':None}
        write_json(self.path,self.data); return {'order_id':decision_id,'fake_broker_only':True}
    def order(self,order_id):
        o=self.data['orders'][order_id]; q=self.quote
        if o['status']=='ACCEPTED' and q is not None and q.symbol==o['symbol'] and q.valid(self.clock()) and instant(q.received_at)>instant(o['submitted_at']):
            price=q.ask if o['side']=='LONG' else q.bid
            if (o['side']=='LONG' and price<=o['limit']) or (o['side']=='SHORT' and price>=o['limit']):
                o.update(status='FILLED',filled=o['quantity'],remaining=0,average_price=price)
                self.data['position']+=(1 if o['side']=='LONG' else -1)*o['quantity']; write_json(self.path,self.data)
        return o
    def cancel(self,order_id,*args):
        o=self.data['orders'][order_id]
        if o['status']=='ACCEPTED': o.update(status='CANCELLED',remaining=0);write_json(self.path,self.data)
