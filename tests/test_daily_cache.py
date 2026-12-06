import copy
from datetime import datetime,timedelta
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from api.daily_cache import update_state,requested_count
from api.market_cache_store import encode_state,decode_state
from api.market_session import KST
from api.market_worker import refresh_market,universe

STOCK={'code':'005930','name':'삼성전자'}
NOW=datetime(2026,12,4,19,tzinfo=KST)


def candles(n=400):
    index=pd.bdate_range(end='2026-12-04',periods=400)
    if n>400:index=index.append(pd.bdate_range('2026-12-07',periods=n-400))
    close=1000+np.sin(np.arange(n)/8)*100+np.arange(n)*.1
    return pd.DataFrame({'Open':close,'High':close+10,'Low':close-10,'Close':close,'Volume':100},index=index)


class TailSource:
    def __init__(self,df):self.df=df;self.counts=[]
    def __call__(self,code,count):self.counts.append(count);return self.df.tail(count).copy()


class DailyCacheTests(unittest.TestCase):
    def seed(self):return update_state(STOCK,None,TailSource(candles()),NOW)
    def assert_ema(self,state,df):
        rows=state['bars']+state['live']
        for n in (5,20,60):
            self.assertAlmostEqual(rows[-1]['ema'+str(n)],df.Close.ewm(span=n,adjust=False).mean().iloc[-1],places=9)

    def test_initial_seed_then_incremental_equals_full_recalculation(self):
        old=self.seed();source=TailSource(candles(401))
        self.assertEqual(len(old['bars']),400)
        updated=update_state(STOCK,old,source,NOW+timedelta(days=3))
        self.assertEqual(source.counts,[8]);self.assertEqual(len(updated['bars']),401)
        self.assertEqual(updated['live'],[]);self.assert_ema(updated,source.df)

    def test_intraday_repeated_refresh_does_not_compound_ema(self):
        old=self.seed();source=TailSource(candles(401));now=NOW.replace(day=7,hour=15)
        first=update_state(STOCK,old,source,now)
        self.assertEqual(len(first['bars']),400);self.assertEqual(len(first['live']),1)
        source.df.iloc[-1,source.df.columns.get_loc('Close')]+=3
        source.df.iloc[-1,source.df.columns.get_loc('High')]+=3
        second=update_state(STOCK,decode_state(encode_state(first)),source,now+timedelta(minutes=1))
        self.assertEqual(len(second['bars']),400);self.assertEqual(len(second['live']),1)
        self.assert_ema(second,source.df)
        final=update_state(STOCK,second,source,now.replace(hour=19))
        self.assertEqual(len(final['bars']),401);self.assertEqual(final['live'],[])
        self.assert_ema(final,source.df)

    def test_missed_days_are_filled_not_just_one_day(self):
        old=self.seed();source=TailSource(candles(405))
        result=update_state(STOCK,old,source,NOW+timedelta(days=7))
        self.assertEqual(len(result['bars']),405);self.assert_ema(result,source.df)

    def test_adjusted_prices_trigger_history_rebuild(self):
        old=self.seed();df=candles(401)
        df.loc[:,['Open','High','Low','Close']]*=.5
        source=TailSource(df)
        result=update_state(STOCK,old,source,NOW+timedelta(days=3))
        self.assertTrue(result['rebuilt']);self.assertEqual(len(source.counts),2)
        self.assertGreater(source.counts[1],400);self.assert_ema(result,df)
        self.assertEqual(result['bars'][0]['Close'],df.Close.iloc[0])

    def test_weekly_audit_and_compressed_round_trip(self):
        old=self.seed();restored=decode_state(encode_state(old))
        self.assertEqual(restored,old)
        self.assertNotIn('bars',encode_state(old))
        self.assertGreaterEqual(requested_count(old,NOW+timedelta(days=7)),400)
        result=update_state(STOCK,old,TailSource(candles(405)),NOW+timedelta(days=7))
        self.assert_ema(result,candles(405))

    def test_bad_response_never_changes_saved_state(self):
        old=self.seed();original=copy.deepcopy(old)
        with self.assertRaises(ValueError):
            update_state(STOCK,old,lambda *a,**k:pd.DataFrame(),NOW)
        self.assertEqual(old,original)

    def test_missing_overlap_requires_full_coverage(self):
        old=self.seed();source=TailSource(candles(405).tail(1))
        with self.assertRaisesRegex(ValueError,'cover cached revision'):
            update_state(STOCK,old,source,NOW+timedelta(days=7))
        self.assertEqual(len(source.counts),2)

    def test_audit_does_not_shift_ema_seed_to_earlier_dates(self):
        old=self.seed();df=candles(405)
        earlier=df.iloc[:5].copy();earlier.index=pd.bdate_range(end=df.index[0]-pd.Timedelta(days=1),periods=5)
        result=update_state(STOCK,old,TailSource(pd.concat([earlier,df])),NOW+timedelta(days=7))
        self.assertEqual(result['bars'][0]['date'],old['bars'][0]['date'])
        self.assert_ema(result,df)

    def test_legacy_short_history_is_expanded_once_then_returns_to_tail_updates(self):
        old=self.seed();old.pop('history_target',None)
        recent=candles()
        earlier=pd.DataFrame({k:([100]*600 if k=='Volume' else [900]*600) for k in recent.columns},
                             index=pd.bdate_range(end=recent.index[0]-pd.Timedelta(days=1),periods=600))
        all_bars=pd.concat([earlier,recent]);source=TailSource(all_bars)
        expanded=update_state(STOCK,old,source,NOW)
        self.assertEqual(source.counts,[1000]);self.assertEqual(len(expanded['bars']),1000)
        self.assertTrue(expanded['history_expanded']);self.assert_ema(expanded,all_bars)
        source.df=pd.concat([all_bars,candles(401).iloc[-1:]])
        updated=update_state(STOCK,expanded,source,NOW+timedelta(days=3))
        self.assertEqual(source.counts,[1000,8]);self.assertEqual(len(updated['bars']),1001)
        self.assert_ema(updated,source.df)

    def test_lagging_provider_cannot_delete_confirmed_tail(self):
        old=self.seed();snapshot=copy.deepcopy(old)
        with self.assertRaisesRegex(ValueError,'regressed'):
            update_state(STOCK,old,TailSource(candles().iloc[:-1]),NOW+timedelta(days=3))
        self.assertEqual(old,snapshot)


class FakeStore:
    def __init__(self):self.states={};self.scans={};self.claimed=False
    def claim(self):self.claimed=True;return True
    def release(self):self.claimed=False
    def read_states(self,codes):return {c:copy.deepcopy(self.states[c]) for c in codes if c in self.states}
    def save_states(self,states):self.states.update(copy.deepcopy(states))
    def save_scan(self,key,scan):self.scans[key]=scan


class MarketWorkerTests(unittest.TestCase):
    def test_candidate_is_delivered_while_earlier_quote_is_still_waiting(self):
        from threading import Event
        release=Event(); store=FakeStore()
        candidate={'code':'000002','kind':'pullback','cross_age':0,'gap5_pct':0}
        state={'bars':[{'date':'2026-12-04'}],'live':[],'candidate':None,
               'requested_bars':1,'downloaded_bars':1,'rebuilt':False,'fetched_at':NOW.isoformat()}

        def update(stock,*args):
            if stock['code']==STOCK['code']:
                if not release.wait(3):raise RuntimeError('Candidate was not delivered before slow quote')
                return dict(state)
            return dict(state,candidate=candidate)

        def deliver(result):
            self.assertEqual(result['code'],'000002')
            self.assertFalse(store.scans)
            release.set()

        with patch('api.market_worker.update_state',side_effect=update):
            scan=refresh_market('1900',now=NOW,store=store,
                stocks=[STOCK,{'code':'000002','name':'B'}],on_candidate=deliver)
        self.assertEqual(scan['failed'],0)
        self.assertEqual(len(scan['results']),1)

    def test_full_catalog_includes_unsaved_symbols_and_excludes_indices(self):
        codes={s['code'] for s in universe()}
        self.assertIn('005930',codes);self.assertGreater(len(codes),3000)
        self.assertNotIn('KOSPI',codes);self.assertNotIn('KOSDAQ',codes)

    def test_resume_reuses_successful_symbols_and_retries_failed_one(self):
        store=FakeStore();source=TailSource(candles());stocks=[STOCK,{'code':'000001','name':'B'}]
        def fetch(code,count):
            if code=='000001':raise ValueError('temporary failure')
            return source(code,count)
        with patch('api.market_worker.PacedFetch',side_effect=lambda fetch:fetch):
            first=refresh_market('1900',now=NOW,store=store,stocks=stocks,fetch=fetch)
            self.assertEqual(first['failed'],1);self.assertEqual(len(store.states),1)
            second=refresh_market('1900',now=NOW,store=store,stocks=stocks,fetch=source)
        self.assertEqual(second['failed'],0);self.assertEqual(second['reused_symbols'],1)
        self.assertEqual(len(source.counts),2);self.assertFalse(store.claimed)

    def test_stale_quotes_are_not_recommended_and_all_failures_publish_nothing(self):
        store=FakeStore();now=NOW+timedelta(days=3)
        with patch('api.market_worker.PacedFetch',side_effect=lambda fetch:fetch):
            result=refresh_market('1900',now=now,store=store,stocks=[STOCK],fetch=TailSource(candles()))
            self.assertEqual(result['stale_symbols'],1);self.assertEqual(result['results'],[])
            bad=FakeStore()
            with self.assertRaises(RuntimeError):
                refresh_market('1900',now=now,store=bad,stocks=[STOCK],fetch=lambda *a,**k:pd.DataFrame())
            self.assertEqual(bad.scans,{});self.assertFalse(bad.claimed)

    def test_early_manual_seed_is_not_reused_at_evening_slot(self):
        store=FakeStore();source=TailSource(candles())
        with patch('api.market_worker.PacedFetch',side_effect=lambda fetch:fetch):
            refresh_market('1900',now=NOW.replace(hour=8),store=store,stocks=[STOCK],fetch=source)
            result=refresh_market('1900',now=NOW,store=store,stocks=[STOCK],fetch=source)
        self.assertEqual(len(source.counts),2);self.assertEqual(result['reused_symbols'],0)

    def test_morning_reuses_previous_confirmed_close_without_quote_request(self):
        store=FakeStore();source=TailSource(candles())
        with patch('api.market_worker.PacedFetch',side_effect=lambda fetch:fetch):
            refresh_market('1900',now=NOW,store=store,stocks=[STOCK],fetch=source)
            result=refresh_market('1900',now=NOW.replace(day=7,hour=8,minute=30),store=store,stocks=[STOCK],fetch=source)
        self.assertEqual(len(source.counts),1)
        self.assertEqual(result['requested_bars'],0);self.assertEqual(result['reused_symbols'],1)


if __name__=='__main__':unittest.main()
