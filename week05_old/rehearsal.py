"""Explicit SYNTHETIC offline decision routing; never constructs an NH broker."""
import tempfile
from pathlib import Path
from week05_old.tests.fixtures import Broker,Provider,decision,packet,event,candidate,quote,edge,I,NOW
from week05_old.execution.engine import TradingEngine
from week05_old.execution.journal import Journal
from week05_old.llm.engine import DecisionEngine
from week05_old.backtest.costs import Costs
from week05_old.data.dataset import write


def main():
    rows=[]
    for name,value,failure in [('model_no_trade',decision('NO_TRADE'),None),
                               ('model_long',decision(),None),
                               ('model_opposite_unvalidated',decision('ENTER_SHORT',side='SHORT'),None),
                               ('model_failed',None,TimeoutError())]:
        with tempfile.TemporaryDirectory() as directory:
            journal=Journal(Path(directory)/'state.sqlite');broker=Broker()
            provider=Provider(value,failure)
            engine=TradingEngine(broker,journal,I,Costs(.5,1,0),'LLM_DECISION',DecisionEngine(provider,clock=lambda:NOW))
            engine.reconcile(NOW)
            status=engine.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())
            rows.append({'scenario':name,'status':status,'submitted_to_fake_broker':broker.sent,
                         'position_after_ack':engine.state['position'],'real_nh_orders':0})
            journal.close()
    write('week05_old/results/routing_rehearsal.json',{'synthetic':True,'provider':'DETERMINISTIC_FAKE',
        'broker':'IN_MEMORY_FAKE','real_nh_orders':0,'real_model_calls':0,'scenarios':rows})
    print('SYNTHETIC routing rehearsal complete; real NH orders = 0')


if __name__=='__main__':main()
