"""Scan the market and optionally send candidates as they are found."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api.market_session import KST
from api.market_cache_store import MarketCacheStore
from api.market_worker import refresh_market
from api.recommendation_universe import load_recommendation_universe
from api.telegram_notifications import in_slot_window,is_trading_day,run_notification,send_streamed_candidate,slot_target,telegram_settings,SLOTS


def scheduled_slot(now):
    for slot in reversed(SLOTS):
        if in_slot_window(slot,now):return slot
    raise ValueError('Outside scheduled slot windows; use --slot for a cache-only run')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot',choices=list(SLOTS))
    parser.add_argument('--send',action='store_true',help='Send actual Telegram recommendations')
    args=parser.parse_args()
    now=datetime.now(KST)
    slot=args.slot or scheduled_slot(now)
    store=None
    completion_key=f'{now.date()}:{slot}:delivery_complete'
    if args.send:
        if not in_slot_window(slot,now):
            print({'status':'skipped','reason':'outside_slot_window'});return
        if not is_trading_day(now.date()):
            print({'status':'skipped','reason':'market_closed'});return
        telegram_settings()
        store=MarketCacheStore()
        if store.find_scan(completion_key) is not None:
            print({'status':'skipped','reason':'delivery_already_complete'});return
    delivery_failures=[]
    stocks=load_recommendation_universe()
    print(f'Eligible stocks: {len(stocks)}',flush=True)
    last_attempt=None

    def deliver(candidate):
        nonlocal last_attempt
        if last_attempt is not None:
            time.sleep(max(0,1.05-(time.monotonic()-last_attempt)))
        try:
            status=send_streamed_candidate(slot,now.date(),candidate)
            print(f'Bowl delivery {candidate["code"]}: {status}',flush=True)
            if status!='sent':delivery_failures.append(candidate['code'])
        except Exception:
            delivery_failures.append(candidate['code'])
            print(f'Bowl delivery failed for {candidate["code"]}; see delivery state',flush=True)
        finally:
            last_attempt=time.monotonic()

    if args.send:
        try:
            trend=run_notification(slot,now=now,delivery_budget=600,trend_only=True,
                                   eligible_codes={stock['code'] for stock in stocks})
            print(trend,flush=True)
            if trend['status']=='skipped' and trend.get('reason') not in {'sent','empty'}:
                delivery_failures.append('trendline')
        except RuntimeError as error:
            delivery_failures.append('trendline')
            print(f'Trendline recommendation failed: {error}; continuing the bowl scan',flush=True)
        last_attempt=time.monotonic()
    scan=refresh_market(slot,store=store,stocks=stocks,scope='eligible_stocks',allow_closed=not args.send,
                        on_candidate=deliver if args.send else None)
    if scan.get('status')=='skipped':print(scan);return
    print({**{k:v for k,v in scan.items() if k not in {'results','dates'}},
           'candidates':len(scan['results'])},flush=True)
    if delivery_failures:
        raise RuntimeError(f'Unconfirmed recommendation deliveries: {len(delivery_failures)}')
    if args.send:
        finished=datetime.now(KST)
        met_target=finished<=slot_target(slot,now)
        print({'finished_at':finished.isoformat(),'met_target':met_target},flush=True)
        store.save_scan(completion_key,{'completed':True,'candidates':len(scan['results']),
                                         'finished_at':finished.isoformat(),'met_target':met_target})


if __name__=='__main__':main()
