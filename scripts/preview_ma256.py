"""Full-market close-based preview, saved locally; never sends Telegram."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api.market_cache_store import encode_state,decode_state
from api.market_session import KST,completed_daily_count
from api.market_worker import refresh_market,universe
from api.ma256 import ma256_messages

ROOT=Path(__file__).resolve().parents[1]


class LocalStore:
    def __init__(self,directory):
        self.directory=directory;directory.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(directory/'daily.sqlite3')
        self.db.execute('CREATE TABLE IF NOT EXISTS candles(symbol TEXT PRIMARY KEY,state TEXT NOT NULL)')
        self.db.commit();self.lock=None

    def claim(self):
        try:
            self.lock=sqlite3.connect(self.directory/'worker-lock.sqlite3',timeout=.1)
            self.lock.execute('BEGIN IMMEDIATE')
            return True
        except sqlite3.OperationalError:return False

    def release(self):
        if self.lock:self.lock.close();self.lock=None

    def read_states(self,codes):
        rows=self.db.execute('SELECT symbol,state FROM candles WHERE symbol IN ('+','.join('?' for _ in codes)+')',codes)
        return {code:decode_state(json.loads(state)) for code,state in rows}

    def save_states(self,states):
        self.db.executemany('INSERT INTO candles VALUES (?,?) ON CONFLICT(symbol) DO UPDATE SET state=excluded.state',
            [(code,json.dumps(encode_state(state),ensure_ascii=False)) for code,state in states.items()])
        self.db.commit()

    def save_scan(self,key,scan):
        (self.directory/'latest_scan.json').write_text(json.dumps(scan,ensure_ascii=False,indent=2),encoding='utf-8')
        (self.directory/'latest_messages.txt').write_text('\n\n\n'.join(ma256_messages(scan)),encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int,help='Only for a small connection check; omit for full catalog')
    args=parser.parse_args()
    from api.chart_service import fetch_candles
    from api.telegram_notifications import is_trading_day
    from datetime import timedelta,time
    now=datetime.now(KST)
    expected=now.date()
    if now.time()<time(15,30):expected-=timedelta(days=1)
    while not is_trading_day(expected):expected-=timedelta(days=1)
    def confirmed_fetch(code,count):
        df=fetch_candles(code,count=count)
        stop=completed_daily_count(df,now)
        return df.iloc[:stop].copy()
    stocks=universe()
    if args.limit:
        if args.limit<1:parser.error('--limit must be positive')
        stocks=stocks[:args.limit]
    directory=ROOT/'.market-cache'
    store=LocalStore(directory)
    import time as clock
    started=clock.monotonic()
    # Evaluate at the last completed session close; keep actual fetch time in
    # scan metadata. This avoids treating an intraday tail as a stale stock.
    evaluated=datetime.combine(expected,time(19),KST)
    scan=refresh_market('1900',now=evaluated,store=store,stocks=stocks,
                        fetch=confirmed_fetch,allow_closed=True)
    scan['preview_started_at']=now.isoformat()
    scan['preview_finished_at']=datetime.now(KST).isoformat()
    scan['elapsed_seconds']=round(clock.monotonic()-started,2)
    # This is a close-based batch preview. Report its actual time window,
    # not an invented identical per-symbol quote timestamp.
    for result in scan['results']:result.pop('fetched_at',None)
    store.save_scan(f'{expected}:1900',scan)
    print(json.dumps({'latest_close':str(expected),'total':scan['total'],
                     'matched':len(scan['results']),'failed':scan['failed'],
                     'stale':scan['stale_symbols'],'elapsed_seconds':scan['elapsed_seconds']},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
