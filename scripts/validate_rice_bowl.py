"""Frozen-rule exploratory check; the snapshot was already used previously.

No re-tuning thresholds on these results, no independent-validation claim.
Next-session open -> close after 5/10/20 sessions, cost assumption 0.3%.
"""
import json
from pathlib import Path
import sqlite3
import sys
import time
import argparse
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
from api.ma256_features import features,hypothesis_masks,SELECTED_POLICY
from api.market_cache_store import decode_state
from api.rice_bowl import BowlSeries,BOWL_PARAMETERS

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.market-cache/validation_bowl'


def stats(events,policy,horizon):
    d=events[(events.policy==policy)&(events.horizon==horizon)].sort_values(['code','i'])
    keep=[];last={}
    for r in d.itertuples():
        if r.i-last.get(r.code,-10000)<horizon:continue
        last[r.code]=r.i;keep.append(r.Index)
    d=d.loc[keep]
    if d.empty:return {'n':0,'dates':0}
    daily=d.groupby('date').return_pct.mean()
    ci=None
    if len(daily)>=20:
        rng=np.random.default_rng(224)
        sample=rng.choice(daily.to_numpy(),size=(2000,len(daily)),replace=True).mean(axis=1)
        ci=list(map(float,np.quantile(sample,[.025,.975])))
    return {'n':len(d),'symbols':int(d.code.nunique()),'dates':len(daily),'up_after_cost_pct':float((d.return_pct>0).mean()*100),
            'mean_return_pct':float(d.return_pct.mean()),'equal_date_return_pct':float(daily.mean()),
            'date_bootstrap_ci95':ci,
            'first_signal':d.date.min(),'last_signal':d.date.max()}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--panel',action='store_true',help='Use the declared longer-history research panel')
    args=parser.parse_args()
    out=OUT
    codes=None
    if args.panel:
        from scripts.enrich_bowl_panel import PREVIOUS,CONTROLS
        codes=set(PREVIOUS+CONTROLS);out=ROOT/'.market-cache/validation_bowl_panel'
    start=time.monotonic();out.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(ROOT/'.market-cache/daily.sqlite3');events=[];latest=[]
    coverage={'cached':0,'at_least_320':0,'stable_224_seed':0,'v2_current':0}
    for n,(code,raw) in enumerate(db.execute('SELECT symbol,state FROM candles ORDER BY symbol'),1):
        if codes is not None and code not in codes:continue
        coverage['cached']+=1;state=decode_state(json.loads(raw))
        df=pd.DataFrame(state['bars']).set_index('date');df.index=pd.to_datetime(df.index)
        if len(df)<320:continue
        coverage['at_least_320']+=1
        f=features(df,averages={p:df['ema'+str(p)] for p in (5,20,60)})
        bowl=BowlSeries(df,f);old=hypothesis_masks(f)[SELECTED_POLICY].to_numpy(bool)
        if str(df.index[-1].date())=='2026-12-04':
            coverage['stable_224_seed']+=int(bowl.seed_gap[-1]<=.5)
            coverage['v2_current']+=int(old[-1])
            result=bowl.evaluate(len(df)-1)
            if result:latest.append({'code':code,'name':state['name'],'price':float(df.Close.iloc[-1]),**result})
        possible=pd.Series(bowl.cross).rolling(21,min_periods=1).max().to_numpy(bool)|old
        for i in np.flatnonzero(possible):
            if i<319:continue
            match=bowl.evaluate(int(i))
            policies=[]
            if old[i]:policies.append('v2_baseline')
            if match:
                policies.append('bowl_all')
                policies.append('bowl_prepare' if match['stage']=='bowl_prepare' else 'bowl_third')
                policies.append(match['stage']+'_only')
            if not policies:continue
            for horizon in (5,10,20):
                if i+horizon>=len(df):continue
                entry=float(df.Open.iloc[i+1]);exit_price=float(df.Close.iloc[i+horizon])
                for policy in policies:
                    events.append({'code':code,'date':str(df.index[i].date()),'i':int(i),
                        'policy':policy,'horizon':horizon,'return_pct':(exit_price/entry-1-.003)*100})
        if n%500==0:print(f'Bowl check {n}',flush=True)
    db.close()
    columns=['code','date','i','policy','horizon','return_pct']
    events=pd.DataFrame(events,columns=columns)
    events.to_csv(out/'events.csv',index=False)
    policies=['v2_baseline','bowl_all','bowl_prepare','bowl_third',
              'bowl_breakout_only','bowl_retest_only','bowl_resume_only','bowl_range_retest_only']
    report={'mode':'exploratory_reused_snapshot','independent_validation':False,
            'thresholds_tuned_on_results':False,'cost':.003,'entry':'next_session_open',
            'parameters':BOWL_PARAMETERS,'coverage':coverage,'current':latest,
            'results':{p:{str(h):stats(events,p,h) for h in (5,10,20)} for p in policies},
            'limitations':['400-bar bootstrap snapshot limits 224-EMA history and evaluation span',
                'seed-sensitivity check is not proof of convergence to an infinitely warmed EMA',
                'same snapshot used for prior development; no unseen holdout or probability claim',
                'current-listed universe survivorship bias and adjusted-history limitations',
                'no intraday execution, limit locks or slippage simulation',
                'OHLCV cannot prove accumulation by particular investors',
                'No bootstrap interval is reported below 20 signal dates; tiny samples cannot establish a win rate'],
            'seconds':round(time.monotonic()-start,2)}
    report['scope']='declared_panel' if args.panel else 'all_cached_symbols'
    if args.panel:
        report['mode']='exploratory_declared_panel'
        report['panel_definition']={'previous_watchlist':PREVIOUS,'fixed_controls':CONTROLS}
        report['limitations'].append('Declared 30-symbol panel is not a full-market or random-sample backtest')
        report['limitations'][0]='Panel requested up to 1,000 bars; newly listed symbols may have less history'
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
