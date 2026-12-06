"""Validate predeclared 256 refinements from the frozen local OHLCV cache.

No network, no orders, no notifications. Next open entry, stop-first ambiguous
bars, five-session maximum hold, ten-bar signal cooldown per symbol/policy.
Training -> validation for selection; report the test once after selection.
Current listed universe implies survivorship bias; this is not profitability
proof or a personalized probability estimate.
"""
import json
from pathlib import Path
import sqlite3
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
from api.market_cache_store import decode_state
from api.ma256_features import features,hypothesis_masks,FEATURE_VERSION

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.market-cache/validation_256'
COST=.003
TARGET=.03
STOP=.03
HOLD=5
TRAIN_END='2026-06-30'
VALID_START='2026-07-01'
VALID_END='2026-08-31'
TEST_START='2026-09-01'


def outcome(df,i):
    if i+HOLD>=len(df):return None
    entry=float(df.Open.iloc[i+1])
    if not np.isfinite(entry) or entry<=0:return None
    future=df.iloc[i+1:i+HOLD+1]
    exit_price=float(future.Close.iloc[-1]);reason='timeout';exit_i=i+HOLD
    # Gaps beyond stop execute at the worse opening price. Targets are
    # credited at the target only; same-bar target/stop always loses.
    for offset,(_,bar) in enumerate(future.iterrows(),1):
        if bar.Open<=entry*(1-STOP):exit_price=float(bar.Open);reason='stop';exit_i=i+offset;break
        if bar.Low<=entry*(1-STOP):exit_price=entry*(1-STOP);reason='stop';exit_i=i+offset;break
        if bar.High>=entry*(1+TARGET):exit_price=entry*(1+TARGET);reason='target';exit_i=i+offset;break
    return {'return_pct':(exit_price/entry-1-COST)*100,'target_hit':reason=='target',
            'exit_reason':reason,'exit_date':str(df.index[exit_i].date()),
            'close5_return_pct':(float(future.Close.iloc[-1])/entry-1-COST)*100,
            'close5_up':float(future.Close.iloc[-1])>entry*(1+COST)}


def collect():
    db=sqlite3.connect(ROOT/'.market-cache/daily.sqlite3')
    events=[];current=[];names={};histories=[]
    for n,(code,raw) in enumerate(db.execute('SELECT symbol,state FROM candles ORDER BY symbol'),1):
        state=decode_state(json.loads(raw));bars=state['bars'];names[code]=state['name']
        if len(bars)<120:continue
        df=pd.DataFrame(bars).set_index('date');df.index=pd.to_datetime(df.index)
        f=features(df,averages={p:df['ema'+str(p)] for p in (5,20,60)})
        masks=hypothesis_masks(f)
        recent=f.iloc[-1].to_dict()
        for k,v in list(recent.items()):
            if isinstance(v,(np.integer,np.floating,np.bool_)):recent[k]=v.item()
        current.append({'code':code,'name':names[code],'date':str(df.index[-1].date()),
                        'close':float(df.Close.iloc[-1]),**recent,
                        **{k:bool(v.iloc[-1]) for k,v in masks.items()}})
        for i in np.flatnonzero(f.baseline.to_numpy()):
            if i<119:continue
            result=outcome(df,int(i))
            if result is None:continue
            row={'code':code,'name':names[code],'i':int(i),'date':str(df.index[i].date()),**result}
            row.update(f.iloc[i].to_dict())
            row.update({k:bool(v.iloc[i]) for k,v in masks.items()})
            events.append(row)
        if n%500==0:print(f'Historical features {n}',flush=True)
    db.close()
    return pd.DataFrame(events),pd.DataFrame(current)


def selected(events,policy,part):
    d=events[events[policy]].sort_values(['code','i'])
    if part=='train':d=d[d.exit_date<=TRAIN_END]
    elif part=='validation':d=d[(d.date>=VALID_START)&(d.exit_date<=VALID_END)]
    elif part=='test':d=d[d.date>=TEST_START]
    keep=[];last={}
    for row in d.itertuples():
        if row.i-last.get(row.code,-10000)<10:continue
        keep.append(row.Index);last[row.code]=row.i
    return d.loc[keep]


def metrics(d):
    if d.empty:return {'n':0,'dates':0}
    daily=d.groupby('date')[['return_pct','close5_return_pct','close5_up','target_hit']].mean()
    # Date-cluster bootstrap, not independent-coin uncertainty per trade.
    rng=np.random.default_rng(256)
    sampled=rng.choice(daily.return_pct.to_numpy(),size=(500,len(daily)),replace=True).mean(axis=1)
    return {'n':len(d),'dates':len(daily),'net_win_pct':float((d.return_pct>0).mean()*100),
            'target_first_pct':float(d.target_hit.mean()*100),
            'close5_up_pct':float(d.close5_up.mean()*100),
            'mean_net_return_pct':float(d.return_pct.mean()),
            'mean_close5_return_pct':float(d.close5_return_pct.mean()),
            'equal_date_net_return_pct':float(daily.return_pct.mean()),
            'date_bootstrap_net_ci95':list(map(float,np.quantile(sampled,[.025,.975])))}


def paired_test_metrics(events,policy):
    """Compare on common signal dates, resampling whole market dates."""
    fields=['return_pct','close5_return_pct','close5_up']
    base=selected(events,'baseline','test').groupby('date')[fields].mean()
    refined=selected(events,policy,'test').groupby('date')[fields].mean()
    common=base.index.intersection(refined.index)
    delta=refined.loc[common]-base.loc[common]
    result={'common_dates':len(common)}
    rng=np.random.default_rng(256)
    for field in fields:
        values=delta[field].to_numpy(float)
        draws=rng.choice(values,size=(5000,len(values)),replace=True).mean(axis=1)
        scale=100 if field=='close5_up' else 1
        result[field]={'mean_difference':float(values.mean()*scale),
                       'date_bootstrap_ci95':list(map(float,np.quantile(draws,[.025,.975])*scale))}
    return result


def main():
    OUT.mkdir(parents=True,exist_ok=True);start=time.monotonic()
    path=OUT/'events.csv';latest=OUT/'current.csv'
    # Recompute inputs on every invocation; no stale feature cache reuse.
    events,current=collect();events.to_csv(path,index=False);current.to_csv(latest,index=False)
    policies=list(hypothesis_masks(features(pd.DataFrame({'Close':range(1,131),'Open':range(1,131),
        'High':range(2,132),'Low':np.arange(130)+.5,'Volume':100}))).keys())
    report={'feature_version':FEATURE_VERSION,'cost':COST,'hold_sessions':HOLD,
            'target':TARGET,'stop':STOP,'train_end':TRAIN_END,'validation_start':VALID_START,
            'validation_end':VALID_END,'test_start':TEST_START,'warmup_bars':120,
            'selection':{},'test':{},'limitations':['current listed universe, survivorship bias',
            'adjusted OHLCV snapshot, not point-in-time corporate-action archive',
            'limited history and correlated symbols; no calibrated probability',
            'OHLC stop-first convention; slippage and limit-lock execution not modeled']}
    for policy in policies:
        report['selection'][policy]={p:metrics(selected(events,policy,p)) for p in ('train','validation')}
        report['selection'][policy]['current_count']=int((current[policy]&(current.date=='2026-12-04')).sum())
    # Select using training/validation only. Require more than a tiny sample,
    # and improvement in both periods, not the current candidate count.
    baseline=report['selection']['baseline']
    eligible=[]
    for policy,r in report['selection'].items():
        if policy=='baseline':continue
        if all(r[p]['n']>=100 and r[p]['dates']>=20 and
               r[p]['close5_up_pct']>baseline[p]['close5_up_pct'] and
               r[p]['equal_date_net_return_pct']>baseline[p]['equal_date_net_return_pct']
               for p in ('train','validation')):
            eligible.append(policy)
    chosen=max(eligible,key=lambda k:report['selection'][k]['validation']['equal_date_net_return_pct']) if eligible else None
    report['chosen_without_test']=chosen
    for policy in ('baseline',chosen) if chosen else ('baseline',):
        report['test'][policy]=metrics(selected(events,policy,'test'))
    if chosen:report['paired_test']=paired_test_metrics(events,chosen)
    report['seconds']=round(time.monotonic()-start,2)
    (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
