"""One-time longer-history check on a declared panel; no notifications.

Includes the previous six watchlist members (selection-biased) and a fixed
cross-sector large-cap comparison panel. Never replaces a full-market scan.
"""
import json
from datetime import datetime,time,timedelta
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.preview_ma256 import LocalStore
from api.market_worker import refresh_market,universe
from api.market_session import KST,completed_daily_count
from api.telegram_notifications import is_trading_day
from api.chart_service import fetch_candles

PREVIOUS=['000815','02826K','085670','185750','251600','486450']
CONTROLS=['005930','000660','105560','000270','005380','035420','066570','051910',
          '012450','055550','086790','017670','005490','009540','042660','010140',
          '003550','006400','068270','207940','015760','096770','032830','033780']
ROOT=Path(__file__).resolve().parents[1]


class PanelStore(LocalStore):
    def save_scan(self,key,scan):
        scan['universe']='declared_research_panel'
        scan['panel_definition']={'previous_watchlist':PREVIOUS,'fixed_controls':CONTROLS}
        (self.directory/'bowl_panel_scan.json').write_text(json.dumps(scan,ensure_ascii=False,indent=2),encoding='utf-8')


def main():
    actual=datetime.now(KST);day=actual.date()
    if actual.time()<time(15,30):day-=timedelta(days=1)
    while not is_trading_day(day):day-=timedelta(days=1)
    codes=set(PREVIOUS+CONTROLS)
    stocks=[s for s in universe() if s['code'] in codes]
    def fetch(code,count):
        df=fetch_candles(code,count=count)
        return df.iloc[:completed_daily_count(df,actual)].copy()
    store=PanelStore(ROOT/'.market-cache')
    scan=refresh_market('1900',now=datetime.combine(day,time(19),KST),store=store,
                        stocks=stocks,fetch=fetch,allow_closed=True)
    print(json.dumps({'total':scan['total'],'failed':scan['failed'],'current':scan['results']},ensure_ascii=True))


if __name__=='__main__':main()
