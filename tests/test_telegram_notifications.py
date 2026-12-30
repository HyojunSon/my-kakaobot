import copy
import json
import os
import threading
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
import requests
from fastapi.testclient import TestClient
from api.index import app
from api.telegram_notifications import (run_notification,is_trading_day,send_message,
    split_telegram_text,TelegramDeliveryError,send_streamed_candidate)
from api.notification_store import NotificationStore,DeliveryStateError

KST=ZoneInfo('Asia/Seoul')


class MemoryStore:
    records={}
    lock=threading.Lock()
    ack_failure=False
    def __init__(self):self.row=None
    def claim(self,key):
        with self.lock:
            old=self.records.get(key)
            if old and old['status'] in {'running','sent','empty','uncertain'}:
                self.row=copy.deepcopy(old);return False
            self.row=copy.deepcopy(old) if old else dict(run_key=key,messages=None,next_part=0,inflight_part=None,message_ids=[])
            self.change(status='running');return True
    def change(self,**values):
        self.row.update(values);self.records[self.row['run_key']]=copy.deepcopy(self.row)
    def prepare(self,messages):self.change(messages=messages)
    def start_part(self):self.change(inflight_part=self.row['next_part'])
    def acknowledge(self,message_id):
        if self.ack_failure:raise DeliveryStateError('State write failed')
        self.change(next_part=self.row['next_part']+1,inflight_part=None,message_ids=self.row['message_ids']+[message_id])
    def finish(self):self.change(status='sent' if self.row['messages'] else 'empty')
    def fail(self,uncertain=False):
        self.change(status='uncertain' if uncertain else 'failed',inflight_part=self.row['inflight_part'] if uncertain else None)


class ScheduledDeliveryTests(unittest.TestCase):
    def setUp(self):
        MemoryStore.records={};MemoryStore.ack_failure=False
        self.now=datetime(2026,12,7,14,30,tzinfo=KST)
        self.scan=dict(results=[{'name':'Fixture','code':'005930','gap':.1}],total=1,failed=0,skipped=0,dates=['2026-12-04'],checked_at='12-07 14:30')
        self.patches=[patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'123:fixture','TELEGRAM_CHAT_ID':'456'}),
            patch('api.telegram_notifications.NotificationStore',MemoryStore),
            patch('api.telegram_notifications.is_trading_day',return_value=True),
            patch('api.market_worker.cached_market_scan',side_effect=lambda *a:self.scan.get('ma256',{'results':[],'failed':0})),
            patch('api.chart_service.load_snapshot',return_value={'fixture':True}),
            patch('api.recommendations.scan_recommendations',return_value=self.scan),
            patch('api.telegram_notifications.send_message',return_value=101)]
        values=[p.start() for p in self.patches]
        for p in self.patches:self.addCleanup(p.stop)
        self.scan_mock=values[-2];self.send=values[-1]

    def test_both_korean_slots_use_existing_scan(self):
        for slot,hour,minute in (('1430',14,30),('1900',19,0)):
            result=run_notification(slot,self.now.replace(hour=hour,minute=minute))
            self.assertEqual(result['status'],'sent')
        self.assertEqual(self.scan_mock.call_count,2);self.assertEqual(self.send.call_count,2)
        self.assertIn('Fixture',self.send.call_args.args[2])

    def test_both_deliveries_continue_after_completion_target(self):
        with patch('api.ma256.ma256_messages',return_value=['candidate']):
            for slot,hour,minute in (('1430',15,1),('1900',19,31)):
                late=self.now.replace(hour=hour,minute=minute)
                self.assertEqual(run_notification(slot,late,trend_only=True)['status'],'sent')
                self.assertEqual(send_streamed_candidate(slot,late.date(),{'code':'005930'},late),'sent')
        self.assertEqual(self.send.call_count,4)

    def test_duplicate_slot_is_not_sent_or_scanned_again(self):
        run_notification('1430',self.now)
        self.assertEqual(run_notification('1430',self.now)['reason'],'sent')
        self.send.assert_called_once();self.scan_mock.assert_called_once()

    def test_snapshot_failure_exposes_stage_but_not_error_contents(self):
        with patch('api.chart_service.load_snapshot',side_effect=ValueError('private detail')):
            with self.assertRaisesRegex(RuntimeError,r'load HTS drawings \(ValueError\)$'):
                run_notification('1430',self.now,trend_only=True)
        self.send.assert_not_called()

    def test_telegram_http_rejection_exposes_only_status(self):
        with patch('api.telegram_notifications.requests.post') as post:
            post.return_value=Mock(status_code=403)
            post.return_value.json.return_value={'ok':False,'description':'private detail'}
            with self.assertRaisesRegex(TelegramDeliveryError,r'^Telegram delivery rejected \(HTTP 403\)$'):
                send_message('123:fixture','456','sample')

    def test_streamed_candidates_are_independent_and_sent_once(self):
        with patch('api.ma256.ma256_messages',return_value=['candidate']):
            for code in ('005930','005930','000660'):
                self.assertEqual(send_streamed_candidate('1430',self.now.date(),{'code':code},self.now),'sent')
        self.assertEqual(self.send.call_count,2)
        self.assertIn('검색 진행 중',self.send.call_args.args[2])
        with patch('api.market_worker.cached_market_scan') as read_scan:
            self.assertEqual(run_notification('1430',self.now,trend_only=True)['status'],'sent')
            read_scan.assert_not_called()
        self.assertEqual(self.send.call_count,3)

    def test_removed_morning_slot_cannot_send(self):
        with self.assertRaises(ValueError):run_notification('0830',self.now.replace(hour=8,minute=30))
        self.send.assert_not_called();self.scan_mock.assert_not_called()

    def test_old_partial_256_delivery_is_never_resumed(self):
        with patch('api.telegram_notifications.notification_messages',return_value=['【256형 기반 추천】 old']):
            self.send.side_effect=TelegramDeliveryError(False)
            with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.send.reset_mock();self.scan_mock.reset_mock()
        self.assertEqual(run_notification('1430',self.now)['reason'],'retired_256_policy_requires_review')
        self.send.assert_not_called();self.scan_mock.assert_not_called()

    def test_previous_selective_v2_delivery_is_not_resumed_after_bowl_upgrade(self):
        old='256형 선별 관찰 후보 · EMA 5/20/60\nold watchlist'
        with patch('api.telegram_notifications.notification_messages',return_value=[old]):
            self.send.side_effect=TelegramDeliveryError(False)
            with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.send.reset_mock();self.scan_mock.reset_mock()
        self.assertEqual(run_notification('1430',self.now)['reason'],'retired_256_policy_requires_review')
        self.send.assert_not_called();self.scan_mock.assert_not_called()

    def test_ma_only_notification_is_not_discarded(self):
        self.scan['results']=[]
        self.scan['ma256']={'results':[{'fixture':True}],'failed':0}
        with patch('api.ma256.ma256_messages',return_value=['밥그릇 3번자리 관찰 후보\nfixture']):
            self.assertEqual(run_notification('1430',self.now)['status'],'sent')
        self.assertIn('밥그릇 3번자리 관찰 후보',self.send.call_args.args[2])
        self.assertNotIn('include_256',self.scan_mock.call_args.kwargs)

    def test_ma_failed_without_any_candidates_is_retryable(self):
        self.scan['results']=[]
        self.scan['ma256']={'results':[],'failed':1}
        with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.assertEqual(next(iter(MemoryStore.records.values()))['status'],'failed')

    def test_zero_candidates_are_silent_and_recorded(self):
        self.scan['results']=[]
        self.assertEqual(run_notification('1430',self.now)['status'],'empty')
        self.assertEqual(run_notification('1430',self.now)['reason'],'empty')
        self.send.assert_not_called()

    def test_all_failed_quotes_are_not_recorded_as_empty(self):
        self.scan.update(results=[],total=2,failed=2)
        with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.assertEqual(next(iter(MemoryStore.records.values()))['status'],'failed')
        self.send.assert_not_called()

    def test_holiday_and_outside_slot_never_scan_or_send(self):
        with patch('api.telegram_notifications.is_trading_day',return_value=False):
            self.assertEqual(run_notification('1430',self.now)['reason'],'market_closed')
        self.assertEqual(run_notification('1430',self.now-timedelta(minutes=1))['reason'],'outside_slot_window')
        self.scan_mock.assert_not_called();self.send.assert_not_called()

    def test_partial_retry_resumes_without_repeating_delivered_part(self):
        with patch('api.telegram_notifications.notification_messages',return_value=['first','second']):
            self.send.side_effect=[101,TelegramDeliveryError(False)]
            with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        row=next(iter(MemoryStore.records.values()))
        self.assertEqual(row['next_part'],1);self.assertEqual(row['status'],'failed')
        self.send.side_effect=None;self.send.return_value=102
        self.assertEqual(run_notification('1430',self.now)['status'],'sent')
        self.assertEqual([c.args[2] for c in self.send.call_args_list],['first','second','second'])
        self.scan_mock.assert_called_once()

    def test_uncertain_send_is_not_automatically_retried(self):
        self.send.side_effect=TelegramDeliveryError(True)
        with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.assertEqual(run_notification('1430',self.now)['reason'],'uncertain')
        self.send.assert_called_once()

    def test_failed_acknowledgement_does_not_repeat_outbound_message(self):
        MemoryStore.ack_failure=True
        with self.assertRaises(RuntimeError):run_notification('1430',self.now)
        self.assertEqual(run_notification('1430',self.now)['reason'],'uncertain')
        self.send.assert_called_once()


class CalendarAndMessageTests(unittest.TestCase):
    def test_real_krx_weekend_holidays_and_year_end(self):
        for day in ('2026-12-05','2026-12-25','2026-12-31','2026-05-01','2026-03-02'):
            self.assertFalse(is_trading_day(datetime.fromisoformat(day).date()),day)
        self.assertTrue(is_trading_day(datetime(2026,12,7).date()))

    def test_utc_crons_match_three_korean_weekday_times(self):
        import re
        root=Path(__file__).parents[1]
        schedules=re.findall(r"cron: '([^']+)'",(root/'.github/workflows/market-recommendations.yml').read_text())
        self.assertEqual(schedules,['30 5 * * 1-5','0 10 * * 1-5'])
        self.assertNotIn('crons',json.loads((root/'vercel.json').read_text()))
        for day in (7,11):
            for cron,(hour,minute) in zip(schedules,((14,30),(19,0))):
                utc=datetime(2026,12,day,hour,minute,tzinfo=KST).astimezone(timezone.utc)
                m,h,_,_,weekdays=cron.split()
                first,last=map(int,weekdays.split('-'))
                self.assertEqual((int(h),int(m)),(utc.hour,utc.minute))
                self.assertTrue(first<=(utc.weekday()+1)%7<=last)

    def test_unicode_telegram_limit_and_plain_text_payload(self):
        text='\U0001f4c8'*3000+'\n<stock & company>'
        chunks=split_telegram_text(text)
        self.assertEqual(''.join(chunks).replace('\n',''),text.replace('\n',''))
        self.assertTrue(all(len(c.encode('utf-16-le'))//2<=4096 for c in chunks))
        response=Mock(status_code=200);response.json.return_value={'ok':True,'result':{'message_id':10}}
        with patch('api.telegram_notifications.requests.post',return_value=response) as post:
            self.assertEqual(send_message('123:fixture','456','<stock & company>'),10)
        self.assertNotIn('parse_mode',post.call_args.kwargs['json'])

    def test_delivery_errors_do_not_expose_token(self):
        token='123:fixture-secret'
        for error,ambiguous in ((requests.ReadTimeout('https://api.telegram.org/bot'+token),True),
                                (requests.ConnectTimeout('https://api.telegram.org/bot'+token),False)):
            with patch('api.telegram_notifications.requests.post',side_effect=error):
                with self.assertRaises(TelegramDeliveryError) as caught:send_message(token,'456','test')
            self.assertEqual(caught.exception.ambiguous,ambiguous)
            self.assertNotIn(token,str(caught.exception))


class SchedulerAuthenticationTests(unittest.TestCase):
    def setUp(self):
        listing = patch('api.recommendation_universe.load_recommendation_universe', return_value=({'code':'005930'},))
        listing.start()
        self.addCleanup(listing.stop)

    def test_missing_wrong_and_valid_authorization(self):
        client=TestClient(app)
        with patch.dict(os.environ,{'CRON_SECRET':'fixture'}),patch('api.telegram_notifications.run_notification',return_value={'status':'empty'}) as run:
            self.assertEqual(client.get('/api/cron/telegram/1430').status_code,401)
            run.assert_not_called()
            self.assertEqual(client.get('/api/cron/telegram/1430',headers={'Authorization':'Bearer wrong'}).status_code,401)
            self.assertEqual(client.get('/api/cron/telegram/1430',headers={'Authorization':'Bearer fixture'}).json(),{'status':'empty'})
            self.assertEqual(client.get('/api/cron/telegram/1200',headers={'Authorization':'Bearer fixture'}).status_code,400)
        with patch.dict(os.environ,{'CRON_SECRET':''}):
            self.assertEqual(client.get('/api/cron/telegram/1430').status_code,503)


class ScanBudgetTests(unittest.TestCase):
    def test_unfinished_quote_is_counted_as_failed_without_waiting(self):
        from api.recommendations import scan_recommendations
        release=threading.Event();finished=threading.Event()
        def blocked(*args):
            release.wait(2);finished.set();return None,0,'2026-12-04'
        snapshot={'stocks':[{'code':'005930','name':'Fixture'}],
                  'drawings':{'005930':[{'type':'trendline'}]}}
        try:
            with patch('api.recommendations.check_symbol',side_effect=blocked):
                scan=scan_recommendations(snapshot,time_budget=.02)
            self.assertFalse(finished.is_set())
            self.assertEqual(scan['failed'],1);self.assertEqual(scan['results'],[])
        finally:
            release.set();finished.wait(2)


class DurableClaimTests(unittest.TestCase):
    def setUp(self):
        self.connection=patch('api.notification_store.server_connection',return_value=('https://test.supabase.co',{'apikey':'fixture'}))
        self.connection.start();self.addCleanup(self.connection.stop)
        self.store=NotificationStore();self.store.http=Mock()

    def responses(self,*rows):
        values=[]
        for row in rows:
            r=Mock(status_code=200);r.json.return_value=row;values.append(r)
        self.store.http.request.side_effect=values

    def old(self,**values):
        return dict(run_key='fixture',owner_id='old-owner',status='running',
                    lease_expires_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),
                    inflight_part=None,messages=['first','second'],next_part=1,message_ids=[101],**values)

    def test_sent_record_is_not_claimed_again(self):
        row=self.old();row['status']='sent';self.responses([],[row])
        self.assertFalse(self.store.claim('fixture'))
        self.assertEqual(self.store.http.request.call_count,2)

    def test_expired_inflight_is_uncertain_not_reclaimed(self):
        row=self.old();row['inflight_part']=1
        self.responses([],[row],[{**row,'status':'uncertain'}])
        self.assertFalse(self.store.claim('fixture'))
        call=self.store.http.request.call_args
        self.assertEqual(call.kwargs['params']['owner_id'],'eq.old-owner')
        self.assertEqual(call.kwargs['json']['status'],'uncertain')
        self.assertEqual(self.store.row['status'],'uncertain')

    def test_expired_safe_claim_uses_atomic_owner_comparison(self):
        row=self.old();self.responses([],[row],[{**row,'owner_id':'new-owner'}])
        self.assertTrue(self.store.claim('fixture'))
        self.assertEqual(self.store.row['next_part'],1)
        filters=self.store.http.request.call_args.kwargs['params']
        self.assertEqual(filters['owner_id'],'eq.old-owner')
        self.assertIn('lease_expires_at',filters)

    def test_lost_claim_cannot_advance_progress(self):
        self.store.row=self.old();self.responses([])
        with self.assertRaises(DeliveryStateError):self.store.acknowledge(102)


if __name__=='__main__':unittest.main()
