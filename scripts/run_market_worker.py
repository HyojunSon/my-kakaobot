"""Run on a scheduled worker; cache first, then optionally deliver Telegram."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api.market_session import KST
from api.market_worker import refresh_market
from api.telegram_notifications import run_notification,SLOTS


def scheduled_slot(now):
    for slot,(hour,minute) in SLOTS.items():
        age=(now-now.replace(hour=hour,minute=minute,second=0,microsecond=0)).total_seconds()
        if 0<=age<7200:return slot
    raise ValueError('Outside scheduled slot windows; use --slot for a cache-only run')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot',choices=list(SLOTS))
    parser.add_argument('--send',action='store_true',help='Send actual Telegram recommendations after refresh')
    args=parser.parse_args()
    now=datetime.now(KST)
    slot=args.slot or scheduled_slot(now)
    if args.send:
        hour,minute=SLOTS[slot]
        age=(now-now.replace(hour=hour,minute=minute,second=0,microsecond=0)).total_seconds()
        if not 0<=age<7200:
            print({'status':'skipped','reason':'outside_slot_window'});return
    scan=refresh_market(slot,allow_closed=not args.send)
    if scan.get('status')=='skipped':print(scan);return
    print({k:v for k,v in scan.items() if k not in {'results','dates'}},flush=True)
    if args.send:
        # Fresh clock ensures an overlong/late scan cannot replay an old slot.
        print(run_notification(slot,delivery_budget=600))


if __name__=='__main__':main()
