"""Restartable full-catalog scan; designed for a worker, never a chat request."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime,timedelta,time as day_time
import json
import logging
import copy
from pathlib import Path
import re
import threading
import time
import traceback
from api.daily_cache import update_state,requested_count,BOOTSTRAP,refresh_cached_signal
from api.ma256_features import SCREENER_VERSION,CURRENT_POLICY
from api.market_cache_store import MarketCacheStore
from api.market_session import KST

logger=logging.getLogger(__name__)


def universe():
    path=Path(__file__).resolve().parents[1]/'data/stock_catalog.json'
    stocks=json.loads(path.read_text(encoding='utf-8'))
    # The shared catalog includes KRX shares and domestic ETFs; indices excluded.
    return sorted({s['code']:s for s in stocks if s['code'] not in {'KOSPI','KOSDAQ'}
                   and re.fullmatch('[0-9A-Z]{6}',s['code'])}.values(),key=lambda s:s['code'])


class PacedFetch:
    def __init__(self,fetch,interval=.3):
        self.fetch=fetch;self.interval=interval;self.lock=threading.Lock();self.next=0
    def __call__(self,*args,**kwargs):
        with self.lock:
            time.sleep(max(0,self.next-time.monotonic()))
            self.next=time.monotonic()+self.interval
        return self.fetch(*args,**kwargs)


def refresh_market(slot,now=None,store=None,stocks=None,fetch=None,allow_closed=False,on_candidate=None,
                   scope='full_catalog'):
    from api.chart_service import fetch_candles
    from api.telegram_notifications import is_trading_day,SLOTS
    if slot not in SLOTS:raise ValueError('Unknown scan slot')
    fixed_now=now
    now=(now or datetime.now(KST)).astimezone(KST)
    if not allow_closed and not is_trading_day(now.date()):return {'status':'skipped','reason':'market_closed'}
    store=store or MarketCacheStore();stocks=universe() if stocks is None else stocks
    if not stocks:raise ValueError('Empty market universe')
    if not store.claim():raise RuntimeError('A market worker is already active')
    key=f'{now.date()}:{slot}'
    hour,minute=SLOTS[slot]
    scheduled=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
    results=[];failed=0;dates=set();requested=0;downloaded=0;reused=0;rebuilt=0;stale=0
    fetch=PacedFetch(fetch or fetch_candles)
    def update(item):
        stock,old=item
        evaluated=(fixed_now or datetime.now(KST)).astimezone(KST)
        expected=evaluated.date()
        if evaluated.time()<day_time(9):expected-=timedelta(days=1)
        while not is_trading_day(expected):expected-=timedelta(days=1)
        # Before open, yesterday's confirmed EMA is already the exact input.
        # No quote request is needed unless a scheduled history audit is due.
        if (evaluated.time()<day_time(9) and old and old.get('bars') and not old.get('live')
                and old.get('name')==stock['name'] and old['bars'][-1]['date']==expected.isoformat()
                and old.get('history_target',0)>=BOOTSTRAP
                and requested_count(old,evaluated)<BOOTSTRAP):
            state=copy.deepcopy(old);state['stale']=False
            return stock['code'],refresh_cached_signal(stock,state,evaluated),True
        # Resume a partially completed round without redownloading fresh symbols.
        fetched=datetime.fromisoformat(old['fetched_at']) if old and old.get('fetched_at') else None
        if (old and old.get('scan_key')==key and old.get('name')==stock['name']
                and old.get('history_target',0)>=BOOTSTRAP
                and fetched>=scheduled and now-fetched<timedelta(hours=1)):
            return stock['code'],refresh_cached_signal(stock,old,evaluated),True
        state=update_state(stock,old,fetch,evaluated)
        latest=(state['bars']+state['live'])[-1]['date']
        state['stale']=latest<expected.isoformat()
        if state['stale']:state['candidate']=None
        if state['candidate']:state['candidate']['fetched_at']=state['fetched_at']
        state['scan_key']=key
        return stock['code'],state,False
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for start in range(0,len(stocks),50):
                batch=stocks[start:start+50]
                cached=store.read_states([s['code'] for s in batch])
                pending={pool.submit(update,(s,cached.get(s['code']))):s for s in batch}
                saved={}
                for future in as_completed(pending):
                    stock=pending[future]
                    try:
                        code,state,was_reused=future.result()
                    except Exception as error:
                        origin = traceback.extract_tb(error.__traceback__)[-1]
                        logger.warning('market_symbol_failed symbol=%s error_type=%s location=%s:%d:%s',
                                       stock['code'],type(error).__name__,Path(origin.filename).name,
                                       origin.lineno,origin.name)
                        failed+=1;continue
                    if not was_reused or cached[code].get('screener_version')!=SCREENER_VERSION:saved[code]=state
                    reused+=int(was_reused)
                    requested+=0 if was_reused else state['requested_bars']
                    downloaded+=0 if was_reused else state['downloaded_bars']
                    rebuilt+=int(not was_reused and state['rebuilt'])
                    stale+=int(state.get('stale',False))
                    if state['candidate']:
                        results.append(state['candidate'])
                        if on_candidate is not None:
                            on_candidate(state['candidate'])
                    bars=state['bars']+state['live']
                    if bars:dates.add(bars[-1]['date'])
                # Commit completed symbols in bounded batches; a crash can resume.
                store.save_states(saved)
                print(f'Market scan {min(start+50,len(stocks))}/{len(stocks)} failed={failed}',flush=True)
        if failed==len(stocks):raise RuntimeError('All market quote requests failed')
        results.sort(key=lambda r:(r['kind']!='pullback',r['cross_age'],abs(r['gap5_pct']),r['code']))
        scan={'results':results,'total':len(stocks),'failed':failed,'dates':sorted(dates),
              'checked_at':now.strftime('%m-%d %H:%M'),'started_at':now.isoformat(),
              'finished_at':datetime.now(KST).isoformat(),'universe':scope,
              'requested_bars':requested,'reused_symbols':reused,'rebuilt_symbols':rebuilt,
              'stale_symbols':stale,'downloaded_bars':downloaded,'screener_version':SCREENER_VERSION,
              'policy':CURRENT_POLICY,'watch_only':True,
              'support_confirmed':sum(bool(r.get('support_confirmed')) for r in results)}
        store.save_scan(key,scan)
        return scan
    finally:store.release()


def cached_market_scan(slot,now):
    scan=MarketCacheStore().read_scan(f'{now.astimezone(KST).date()}:{slot}')
    if scan.get('screener_version')!=SCREENER_VERSION:
        raise RuntimeError('Cached 256 scan uses an old policy; refresh the market worker')
    return scan
