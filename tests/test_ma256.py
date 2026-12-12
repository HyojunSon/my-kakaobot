import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
import pandas as pd
from api.ma256 import check_ma256,check_ma256_baseline,ma256_messages
from api.recommendations import scan_recommendations
from api.telegram_notifications import notification_messages

NOW=datetime(2026,12,5,12,tzinfo=ZoneInfo('Asia/Seoul'))


class Ma256Tests(unittest.TestCase):
    def candles(self):
        return pd.DataFrame({'Close':[200-i for i in range(100)]+[110,120,130]},
                            index=pd.bdate_range('2026-01-01',periods=103))

    def test_reversal_and_persistent_rise_are_distinct(self):
        df=self.candles()
        result=check_ma256_baseline({'code':'000001','name':'테스트'},df,now=NOW)
        self.assertIsNotNone(result)
        self.assertLess(result['ema20'],result['ema5'])
        self.assertLess(result['ema5'],result['ema60'])
        df.Close=list(range(100,203))
        self.assertIsNone(check_ma256({'code':'000001','name':'테스트'},df,now=NOW))

    def test_frozen_requested_cases_match_previous_study(self):
        root=Path(__file__).resolve().parents[2]/'my_hts/docs/recommendation_case_study_202612'
        for code,date,kind in [('062970','2026-12-02','pullback'),('115440','2026-11-30','extended')]:
            path=root/(code+'_candles.csv')
            if not path.exists():self.skipTest('Local frozen case study not available')
            df=pd.read_csv(path,index_col=0,parse_dates=True).loc[:date]
            r=check_ma256_baseline({'code':code,'name':code},df,now=NOW)
            self.assertIsNotNone(r);self.assertEqual(r['kind'],kind)
            live=check_ma256_baseline({'code':code,'name':code},df,
                now=datetime.fromisoformat(date+'T15:00:00+09:00'))
            self.assertTrue(live['provisional']);self.assertFalse(r['provisional'])

    def test_single_fetch_per_stock_and_empty_manual_rows_are_scanned(self):
        stocks=[{'code':'000001','name':'A'},{'code':'000002','name':'B'}]
        snapshot={'stocks':stocks,'drawings':{'000001':[{'type':'trendline'}],'000002':[], 'KOSPI':[]}}
        with patch('api.recommendations.fetch_candles',return_value=self.candles()) as fetch, \
             patch('api.recommendations.check_symbol',return_value=(None,0,'2026-05-25')) as trend, \
             patch('api.ma256.check_ma256',side_effect=check_ma256_baseline):
            scan=scan_recommendations(snapshot,include_256=True,now=NOW)
            self.assertEqual(fetch.call_count,2);trend.assert_called_once()
            self.assertEqual(scan['total'],1);self.assertEqual(scan['ma256']['total'],2)
            self.assertEqual(len(scan['ma256']['results']),2)
            self.assertIn('df',trend.call_args.kwargs)

    def test_strategy_failure_does_not_hide_other_strategy(self):
        snapshot={'stocks':[{'code':'000001','name':'A'}],'drawings':{'000001':[{'type':'trendline'}]}}
        with patch('api.recommendations.fetch_candles',return_value=self.candles()), \
             patch('api.recommendations.check_symbol',side_effect=ValueError()), \
             patch('api.ma256.check_ma256',side_effect=check_ma256_baseline):
            scan=scan_recommendations(snapshot,include_256=True,now=NOW)
        self.assertEqual(scan['failed'],1);self.assertEqual(scan['ma256']['failed'],0)
        self.assertEqual(len(scan['ma256']['results']),1)

    def test_both_categories_and_ma_only_have_explicit_titles(self):
        r=check_ma256_baseline({'code':'000001','name':'테스트'},self.candles(),now=NOW)
        scan={'results':[{'code':'000001','name':'테스트','gap':.1}], 'total':1,
              'failed':0,'skipped':0,'dates':[],'checked_at':'12-05 12:00',
              'ma256':{'results':[r],'failed':0}}
        messages=notification_messages(scan,'1500',NOW)
        self.assertEqual(len(messages),2)
        self.assertIn('【추세선 기반 추천】',messages[0]);self.assertIn('밥그릇 3번자리 관찰 후보',messages[1])
        self.assertNotIn('256',messages[1])
        scan['results']=[]
        self.assertEqual(len(notification_messages(scan,'1500',NOW)),1)
        self.assertIn('EMA',ma256_messages(scan['ma256'])[0])

    def test_protected_status_and_test_routes(self):
        import os
        from fastapi.testclient import TestClient
        from api.index import app
        client=TestClient(app)
        with patch.dict(os.environ,{'CRON_SECRET':'fixture','TELEGRAM_BOT_TOKEN':'123:fixture','TELEGRAM_CHAT_ID':'456'}):
            self.assertEqual(client.post('/api/telegram/test').status_code,401)
            with patch('api.telegram_notifications.send_message',return_value=123) as send:
                response=client.post('/api/telegram/test',headers={'Authorization':'Bearer fixture'})
                self.assertEqual(response.json(),{'status':'sent'});send.assert_called_once()
            with patch('api.notification_store.NotificationStore'),patch('api.market_cache_store.MarketCacheStore'):
                response=client.get('/api/telegram/status',headers={'Authorization':'Bearer fixture'})
                self.assertTrue(response.json()['ready'])


if __name__=='__main__':unittest.main()
