"""Export aggregate research artifacts, with no private account records."""
from pathlib import Path
import argparse
import json


def export(report,live,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True);rows=[]
    for p in report['parameter_results']:
        m=p['closed_session_metrics'];h=p['holdout']
        rows.append({k:p[k] for k in ('id','beta_window','lookback','entry','target','stop','rearm','rearm_sensitivity_only')}|
            {'entry_band_bars_all_captured_sessions':p['gates'].get('ENTRY_BAND_BARS',0),
             'entries_closed_sessions':m['entries'],'completed':m['completed'],'censored':m['censored'],
             'observed_outcomes':m['outcomes'],'target_rate_estimable':m['target_close_rate'],
             'mean_hold_seconds':m['mean_hold_seconds'],'base_net_scenario_usd':m['scenarios']['base']['sum_usd'],
             'stress_net_scenario_usd':m['scenarios']['stress']['sum_usd'],'wide_net_scenario_usd':m['scenarios']['wide']['sum_usd'],
             'base_closed_trade_drawdown_usd':m['scenarios']['base']['closed_trade_drawdown_usd'],
             'base_worst_trade_usd':m['scenarios']['base']['worst_trade_usd'],
             'holdout_completed':h['completed'],'holdout_base_scenario_usd':h['scenarios']['base']['sum_usd'],
             'actual_cost_adjusted_pnl':None,'gates':p['gates']})
    (output/'parameter_comparison.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
    q={k:v for k,v in report['quality'].items() if k!='gaps'}
    q.update(gap_count=len(report['quality']['gaps']),max_gap_seconds=max((g['seconds'] for g in report['quality']['gaps']),default=None))
    summary={k:report[k] for k in ('mode','created_at','pair','data_first','data_last','aligned_bars','exchange_sessions',
        'selection_cutoff','completed_sessions_for_selection','excluded_ongoing_sessions','grid_size','baseline_id','initialization','assumptions',
        'walk_forward','stationarity','grid_sample_diagnostics','decision','live_settings_changed','reason','report_hash')}
    summary['quality']=q;summary['summary_not_execution_permit']=True
    summary['live']={k:live[k] for k in ('run_id','mode','beta','z_min','z_max','z_last','z_observations','entry_band_observations',
        'natural_candidates','gates','decisions','nh_order_requests','stream_counts','account_after','STRATEGY_E2E_SUCCESS')}
    summary['live']['evidence']={k:live['evidence'][k] for k in ('asof','coverage','missing_sources')}
    (output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    chosen=[r for r in rows if r['beta_window']==60 and r['lookback']==60 and r['target']==.5 and r['stop']==3.5]
    fig,axes=plt.subplots(2,2,figsize=(12,8),layout='constrained')
    labels=[str(r['entry']) for r in chosen];x=np.arange(len(labels))
    ax=axes[0,0];ax.bar(x,[r['entry_band_bars_all_captured_sessions'] for r in chosen],color='#537895')
    ax.set(title='Entry-band bars (all captured sessions)',ylabel='Bar observations',xticks=x,xticklabels=labels,xlabel='Entry |Z|')
    ax=axes[0,1];ax.bar(x,[r['completed'] for r in chosen],color='#537895')
    ax.axhline(30,color='#b33b3b',ls='--',label='Minimum completed episodes')
    ax.set(title='Completed price scenarios (closed sessions)',ylabel='Non-overlapping episodes',xticks=x,xticklabels=labels,xlabel='Entry |Z|');ax.legend(fontsize=8)
    ax=axes[1,0]
    ax.bar(x-.17,[r['base_net_scenario_usd'] for r in chosen],.34,label='Base cost assumption',color='#537895')
    ax.bar(x+.17,[r['stress_net_scenario_usd'] for r in chosen],.34,label='Higher cost assumption',color='#c26a4a')
    ax.axhline(0,color='black',lw=.7);ax.set(title='Hypothetical net P&L: NOT verified fills',ylabel='Scenario USD',xticks=x,xticklabels=labels,xlabel='Entry |Z|');ax.legend(fontsize=8)
    ax=axes[1,1];beta=[r for r in report['stationarity']['records'] if 'beta_train_120' in r]
    ax.scatter([r['beta_train_120'] for r in beta],[r['beta_last_120'] for r in beta],alpha=.65,color='#537895')
    mx=max([r[k] for r in beta for k in ('beta_train_120','beta_last_120')]+[1]);ax.plot([0,mx],[0,mx],ls='--',color='#b33b3b')
    ax.set(title='Return-beta stability: disjoint 120-bar windows',xlabel='First 120-return beta',ylabel='Last 120-return beta')
    fig.suptitle('M2K / MYM recalibration — research only, no parameter promotion',fontsize=14)
    fig.supxlabel('Z=1.0 uses rearm=0.75 sensitivity. Other panels: beta/lookback=60, target=0.5, stop=3.5. Missing periods are censored.',fontsize=9)
    fig.savefig(output/'comparison.png',dpi=160);plt.close(fig)
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',required=True);p.add_argument('--live-summary',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    export(json.loads(Path(a.report).read_text()),json.loads(Path(a.live_summary).read_text()),a.out)
