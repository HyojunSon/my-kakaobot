from datetime import datetime
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from api.ma256 import check_ma256_v2 as check_ma256,check_ma256_baseline,ma256_messages
from api.ma256_features import features,hypothesis_masks,SELECTED_POLICY,SCREENER_VERSION
from api.market_cache_store import decode_state
from api.daily_cache import refresh_cached_signal
from api.market_session import KST

NOW=datetime(2026,12,4,19,tzinfo=KST)


class SelectiveMaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures=json.loads((Path(__file__).parent/'fixtures/ma256_cases.json').read_text())

    def state(self,code):return decode_state(self.fixtures[code])
    def frame(self,code):
        df=pd.DataFrame(self.state(code)['bars']).set_index('date')
        df.index=pd.to_datetime(df.index);return df

    def test_real_setup_passes_but_weak_close_is_only_watch(self):
        df=self.frame('000815')
        r=check_ma256({'code':'000815','name':'fixture'},df,now=NOW)
        self.assertIsNotNone(r);self.assertTrue(r['watch_only']);self.assertEqual(r['stage'],'watch')
        self.assertLessEqual(r['volume_ratio'],1);self.assertGreaterEqual(r['prior_volume_peak'],1.5)
        self.assertGreaterEqual(r['bearish_days'],10);self.assertLessEqual(r['spacing_contract'],1)

    def test_original_cross_alone_is_no_longer_recommended(self):
        stock={'code':'051910','name':'fixture'};df=self.frame(stock['code'])
        self.assertIsNotNone(check_ma256_baseline(stock,df,now=NOW))
        self.assertIsNone(check_ma256(stock,df,now=NOW))

    def test_each_new_gate_can_exclude_a_candidate(self):
        f=features(self.frame('000815'))
        self.assertTrue(hypothesis_masks(f)[SELECTED_POLICY].iloc[-1])
        cases={'value20':999_999_999,'gap5_pct':3.01,'daily_return':8.01,'bearish_days':9,
               'contract10':1.01,'gap60_pct':-8.01,'volume_ratio':1.01,'volume_peak10':1.49}
        for key,value in cases.items():
            changed=f.copy();changed.iloc[-1,changed.columns.get_loc(key)]=value
            self.assertFalse(hypothesis_masks(changed)[SELECTED_POLICY].iloc[-1],key)

    def test_future_changes_do_not_change_past_features(self):
        df=self.frame('000815');past=features(df.iloc[:-10])
        changed=df.copy();changed.iloc[-10:,:]*=3
        full=features(changed)
        pd.testing.assert_frame_equal(past,full.iloc[:-10])

    def test_incremental_ema_and_full_recalculation_give_same_selection(self):
        df=self.frame('000815');stock={'code':'000815','name':'fixture'}
        direct=check_ma256(stock,df,now=NOW)
        cached=check_ma256(stock,df,now=NOW,averages={n:df['ema'+str(n)] for n in (5,20,60)})
        self.assertEqual(direct.keys(),cached.keys())
        for key in direct:
            if isinstance(direct[key],float):self.assertAlmostEqual(direct[key],cached[key],places=8)
            else:self.assertEqual(direct[key],cached[key])

    def test_intraday_volume_is_never_reported_as_confirmed_support(self):
        df=self.frame('000815')
        r=check_ma256({'code':'000815','name':'fixture'},df,now=NOW.replace(hour=14,minute=30))
        self.assertTrue(r['provisional']);self.assertEqual(r['stage'],'watch')
        message=ma256_messages({'results':[r],'failed':0})[0]
        self.assertIn('마감 후 다시 확인',message);self.assertIn('매수 신호가 아닙니다',message)

    def test_cache_policy_upgrade_recomputes_without_touching_history(self):
        state=self.state('051910');state.pop('screener_version',None)
        self.assertIsNotNone(state['candidate'])
        with patch('api.chart_service.fetch_candles',side_effect=AssertionError('No download allowed')):
            updated=refresh_cached_signal({'code':'051910','name':'fixture'},state,NOW)
        self.assertEqual(updated['bars'],state['bars']);self.assertIsNone(updated['candidate'])
        self.assertEqual(updated['screener_version'],SCREENER_VERSION)

    def test_validator_next_open_and_ambiguous_bar_are_conservative(self):
        from scripts.validate_ma256 import outcome
        df=pd.DataFrame({'Open':[50]+[100]*6,'Close':[50]+[101]*6,
            'High':[50]+[104]*6,'Low':[50]+[96]*6},index=pd.bdate_range('2026-01-01',periods=7))
        r=outcome(df,0)
        self.assertEqual(r['exit_reason'],'stop');self.assertAlmostEqual(r['return_pct'],-3.3)

    def test_saved_report_keeps_negative_result_and_watch_only_verdict(self):
        report=json.loads((Path(__file__).parents[1]/'data/ma256_validation.json').read_text(encoding='utf-8'))
        self.assertFalse(report['profitability_verified']);self.assertEqual(report['deployment_mode'],'watch_only')
        self.assertFalse(report['independent_test_used_for_selection'])
        self.assertLess(report['test'][SELECTED_POLICY]['mean_net_return_pct'],0)

    def test_server_does_not_accept_a_broad_legacy_scan(self):
        from api.market_worker import cached_market_scan
        with patch('api.market_worker.MarketCacheStore') as store:
            store.return_value.read_scan.return_value={'results':[]}
            with self.assertRaisesRegex(RuntimeError,'old policy'):cached_market_scan('1900',NOW)

    def test_worker_upgrades_reused_signal_without_provider_calls(self):
        from api.market_worker import refresh_market
        from api.daily_cache import BOOTSTRAP
        from tests.test_daily_cache import FakeStore
        store=FakeStore();state=self.state('051910');state.pop('screener_version',None)
        state['scan_key']='2026-12-04:1900';state['fetched_at']=NOW.isoformat();state['name']='fixture'
        state['history_target']=BOOTSTRAP
        store.states['051910']=state
        with patch('api.market_worker.PacedFetch',side_effect=lambda fetch:fetch):
            result=refresh_market('1900',now=NOW,store=store,stocks=[{'code':'051910','name':'fixture'}],
                                  fetch=lambda *a,**k: (_ for _ in ()).throw(AssertionError('No download allowed')))
        self.assertEqual(result['reused_symbols'],1);self.assertEqual(result['results'],[])
        self.assertEqual(store.states['051910']['screener_version'],SCREENER_VERSION)


if __name__=='__main__':unittest.main()
