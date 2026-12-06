"""Scan the market and optionally send candidates as they are found."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api.market_session import KST
from api.market_worker import refresh_market
from api.telegram_notifications import run_notification,send_streamed_candidate,telegram_settings,SLOTS


def scheduled_slot(now):
    for slot,(hour,minute) in SLOTS.items():
        age=(now-now.replace(hour=hour,minute=minute,second=0,microsecond=0)).total_seconds()
        if 0<=age<7200:return slot
    raise ValueError('Outside scheduled slot windows; use --slot for a cache-only run')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot',choices=list(SLOTS))
    parser.add_argument('--send',action='store_true',help='Send actual Telegram recommendations')
    args=parser.parse_args()
    now=datetime.now(KST)
    slot=args.slot or scheduled_slot(now)
    if args.send:
        hour,minute=SLOTS[slot]
        age=(now-now.replace(hour=hour,minute=minute,second=0,microsecond=0)).total_seconds()
        if not 0<=age<7200:
            print({'status':'skipped','reason':'outside_slot_window'});return
    delivery_failures=[]
    last_attempt=None

    def deliver(candidate):
        nonlocal last_attempt
        if last_attempt is not None:
            time.sleep(max(0,1.05-(time.monotonic()-last_attempt)))
        try:
            status=send_streamed_candidate(slot,now.date(),candidate)
            print(f'256 delivery {candidate["code"]}: {status}',flush=True)
            if status!='sent':delivery_failures.append(candidate['code'])
        except Exception:
            delivery_failures.append(candidate['code'])
            print(f'256 delivery failed for {candidate["code"]}; see delivery state',flush=True)
        finally:
            last_attempt=time.monotonic()

    if args.send:
        telegram_settings()
        try:
            print(run_notification(slot,delivery_budget=600,trend_only=True),flush=True)
        except RuntimeError:
            delivery_failures.append('trendline')
            print('Trendline delivery could not be confirmed; continuing the 256 scan',flush=True)
        last_attempt=time.monotonic()
    scan=refresh_market(slot,allow_closed=not args.send,
                        on_candidate=deliver if args.send else None)
    if scan.get('status')=='skipped':print(scan);return
    print({k:v for k,v in scan.items() if k not in {'results','dates'}},flush=True)
    if delivery_failures:
        raise RuntimeError(f'Unconfirmed recommendation deliveries: {len(delivery_failures)}')


if __name__=='__main__':main()
