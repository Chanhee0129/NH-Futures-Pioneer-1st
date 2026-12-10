"""Local-only registration check. Never authenticates or sends orders."""
from .common import *
from .service import validate_policy
from .nh import transport_verified,DEMO

def check():
    validate_policy()
    with process_lock('account'):
        pin=read(PRIVATE/'account_binding.json',{})
        if not (pin.get('source_verified') and pin.get('scope')=='S' and pin.get('host')==DEMO and pin.get('configuration_scope')=='paper.overseas'):
            raise RuntimeError('LOCAL_VERIFIED_DEMO_ACCOUNT_REQUIRED')
        if not transport_verified():raise RuntimeError('LOCAL_TRANSPORT_EVIDENCE_REQUIRED')
        if now()>=at(EXIT_DATE,'08:50:00'):raise RuntimeError('DATED_EXPERIMENT_FINISHED')
    print('LOCAL_REGISTRATION_CHECK_PASS; current market/account checks still required')

if __name__=='__main__':check()
