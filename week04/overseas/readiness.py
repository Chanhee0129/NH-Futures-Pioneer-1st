"""Independent research and present-time gates, with the same fail-closed AND.

Keeping these diagnostics separate is not permission to bypass qualification.
"""
from datetime import timedelta,time
from .qualification import require_qualification
from .market import KST,session_date
from week03.archive.src.common import stamp


def readiness(config,report,now,*,snapshot=None,flat=None,quote_problem='QUOTES_NOT_VERIFIED',evidence_required=True):
    if report is None:research,research_reason='GATE_DISABLED','COMPETITION_MODE_NO_OOS'
    else:
        try:require_qualification(report,config,now);research='PASS';research_reason=None
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            research='NOT_QUALIFIED';research_reason=str(exc) if type(exc) is ValueError else type(exc).__name__
    local=now.astimezone(KST)
    try:session_date(now);session='PASS'
    except ValueError:session='OUTSIDE_CME_SESSION'
    window=config.entry_start<=local.strftime('%H:%M')<config.entry_cutoff
    flatten=local.replace(hour=time.fromisoformat(config.flatten_time).hour,minute=time.fromisoformat(config.flatten_time).minute,second=0,microsecond=0)
    components={'historical_execution_oos':research,'exchange_session':session,
        'operating_entry_window':'PASS' if window else 'ENTRY_WINDOW_CLOSED',
        'exit_time_budget':'PASS' if now+timedelta(seconds=config.max_holding_seconds)<=flatten else 'INSUFFICIENT_EXIT_TIME',
        'evidence':('PASS' if snapshot is not None and snapshot.coverage=='COMPLETE' and 0<=(now-snapshot.asof).total_seconds()<=120 else 'EVIDENCE_NOT_READY') if evidence_required else 'GATE_DISABLED',
        'account':'PASS' if flat is True else 'ACCOUNT_NOT_VERIFIED_FLAT',
        'quotes':quote_problem or 'PASS'}
    return {'components':components,'historical_execution_reason':research_reason,
        'all_pass':all(v in ('PASS','GATE_DISABLED') for v in components.values()),
        'purpose':'diagnostic only; final native candidate/account/cost/O1 checks still required'}
