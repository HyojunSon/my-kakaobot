"""Incremental OHLCV/EMA state. Open-session candles never advance the seed."""
from datetime import datetime,timedelta
import math
import pandas as pd
from api.market_session import completed_daily_count,KST
from api.ma256 import check_ma256
from api.ma256_features import SCREENER_VERSION

VERSION=1
BOOTSTRAP=1000
OVERLAP=5
PERIODS=(5,20,60)
FIELDS=('Open','High','Low','Close','Volume')


def requested_count(state,now):
    rows=(state or {}).get('bars',[])
    if not rows:return BOOTSTRAP
    if state.get('history_target',0)<BOOTSTRAP:return BOOTSTRAP
    last=datetime.fromisoformat(rows[-1]['date']).date()
    gap=max(0,(now.date()-last).days)
    audit=(state or {}).get('audited_at')
    if not audit or (now.date()-datetime.fromisoformat(audit).date()).days>=7:
        return max(BOOTSTRAP,len(rows)+gap+OVERLAP)
    return max(OVERLAP,gap+OVERLAP)


def _records(df):
    result=[]
    for date,row in df.iterrows():
        values={k:float(row[k]) for k in FIELDS}
        if not all(math.isfinite(v) for v in values.values()) or min(values[k] for k in FIELDS[:4])<=0 or values['Volume']<0:
            raise ValueError('Invalid daily cache candle')
        result.append({'date':str(date.date()),**values})
    return result


def update_state(stock,state,fetch,now):
    """Request only the missing tail; rebuild history on observed revisions."""
    if now.tzinfo is None:raise ValueError('Aware time required')
    state=state or {}
    old=state.get('bars',[])
    if state and state.get('version')!=VERSION:raise ValueError('Unsupported daily cache version')
    count=requested_count(state,now)
    df=fetch(stock['code'],count=count)
    requested_bars=count;downloaded_bars=len(df);download_calls=1
    if df.empty:raise ValueError('Empty incremental response')
    df=df.loc[df.index.date<=now.date()].copy()
    if df.empty:raise ValueError('Future-only incremental response')
    incoming=_records(df)
    if old and incoming[-1]['date']<old[-1]['date']:
        raise ValueError('Provider response regressed behind confirmed cache')
    old_by_date={b['date']:b for b in old}
    overlaps=[b for b in incoming if b['date'] in old_by_date]
    changed=any(any(abs(b[k]-old_by_date[b['date']][k])>1e-7 for k in FIELDS[:4]) for b in overlaps)
    supplied_dates={b['date'] for b in incoming}
    missing_overlap=any(incoming[0]['date']<=b['date']<=incoming[-1]['date']
                        and b['date'] not in supplied_dates for b in old)
    # Need an overlapping anchor to establish continuity after downtime.
    rebuild=bool(old) and (changed or missing_overlap or not overlaps)
    expand=bool(old) and state.get('history_target',0)<BOOTSTRAP
    if expand:
        if incoming[0]['date']>old[0]['date']:
            raise ValueError('Expanded provider response does not cover saved history')
        old=[];old_by_date={};rebuild=False
    if rebuild:
        count=max(BOOTSTRAP,len(old)+(now.date()-datetime.fromisoformat(old[0]['date']).date()).days+OVERLAP)
        df=fetch(stock['code'],count=count)
        requested_bars+=count;downloaded_bars+=len(df);download_calls+=1
        df=df.loc[df.index.date<=now.date()].copy()
        incoming=_records(df)
        if not incoming or incoming[0]['date']>old[0]['date']:
            raise ValueError('Provider history does not cover cached revision')
        old=[];old_by_date={}
    elif old:
        # A wider audit response must not silently move the original EMA seed.
        incoming=[b for b in incoming if b['date']>=old[0]['date']]
    invalid=df.attrs.get('last_invalid_date')
    if invalid is not None:
        cutoff=str(pd.Timestamp(invalid).date())
        cutoff=max(cutoff,state.get('quality_cutoff') or cutoff)
        old=[b for b in old if b['date']>cutoff]
        incoming=[b for b in incoming if b['date']>cutoff]
        # A quality boundary inside existing history invalidates all EMA seeds.
        if state.get('quality_cutoff')!=cutoff:
            old=[]
    else:cutoff=state.get('quality_cutoff')
    if cutoff:incoming=[b for b in incoming if b['date']>cutoff]
    if not incoming:raise ValueError('No candles after quality boundary')
    first=incoming[0]['date']
    rows=[dict(b) for b in old if b['date']<first]
    previous=rows[-1] if rows else None
    for bar in incoming:
        bar=dict(bar)
        for n in PERIODS:
            bar['ema'+str(n)]=(bar['Close'] if previous is None else
                previous['ema'+str(n)]+2/(n+1)*(bar['Close']-previous['ema'+str(n)]))
        rows.append(bar);previous=bar
    frame=pd.DataFrame(rows).set_index('date')
    frame.index=pd.to_datetime(frame.index)
    completed=completed_daily_count(frame,now)
    confirmed=rows[:completed]
    live=rows[completed:]
    averages={n:frame['ema'+str(n)] for n in PERIODS}
    candidate=check_ma256(stock,frame,now=now,averages=averages)
    full=count>=max(BOOTSTRAP,len(state.get('bars',[])))
    return {'version':VERSION,'screener_version':SCREENER_VERSION,'history_target':max(BOOTSTRAP,state.get('history_target',0)),
            'history_expanded':expand,'bars':confirmed,'live':live,
            'quality_cutoff':cutoff,
            'audited_at':now.isoformat() if full else state.get('audited_at'),
            'fetched_at':now.isoformat(),'name':stock['name'],
            'candidate':candidate,'requested_count':count,'rebuilt':rebuild,
            'requested_bars':requested_bars,'downloaded_bars':downloaded_bars,'download_calls':download_calls}


def refresh_cached_signal(stock,state,now):
    """Upgrade analysis without redownloading an unchanged OHLCV series."""
    if state.get('screener_version')==SCREENER_VERSION:return state
    state=dict(state)
    rows=state['bars']+state.get('live',[])
    frame=pd.DataFrame(rows).set_index('date');frame.index=pd.to_datetime(frame.index)
    if state.get('quality_cutoff'):frame.attrs['last_invalid_date']=pd.Timestamp(state['quality_cutoff'])
    candidate=None if state.get('stale') else check_ma256(stock,frame,now=now,
        averages={n:frame['ema'+str(n)] for n in PERIODS})
    if candidate:candidate['fetched_at']=state['fetched_at']
    state.update(candidate=candidate,screener_version=SCREENER_VERSION)
    return state
