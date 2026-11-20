import argparse
from pathlib import Path
from week05_old.data.dataset import load,write
from week05_old.backtest.study import study


def main():
    p=argparse.ArgumentParser(description='Ex-post event price study; no trade-performance claim.')
    p.add_argument('--data',type=Path,default=Path('week05_old/results/market_sample.json'))
    p.add_argument('--out',type=Path,default=Path('week05_old/results/event_study.json'))
    args=p.parse_args();data,bars,events=load(args.data)
    result={s:study(events,bars,s) for s in sorted({b.symbol for b in bars})}
    write(args.out,{'data_scope':data.get('scope'),'synthetic':data['synthetic'],'results':result})
    print('Event study written:',args.out)


if __name__=='__main__':main()
