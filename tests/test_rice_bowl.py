import unittest
import numpy as np
import pandas as pd
import json
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
from api.ma256_features import features
from api.rice_bowl import BowlSeries
from api.ma256 import check_ma256,ma256_messages
from api.market_cache_store import decode_state


def cycle():
    c=np.r_[np.full(500,120.),np.linspace(120,80,20),
            80+np.sin(np.arange(90)/3),np.linspace(81,95,20),[100.,100.,102.,95.]]
    df=pd.DataFrame({'Close':c,'Open':c-.3,'High':c+.2,'Low':c-.6,'Volume':20_000_000.},
                    index=pd.bdate_range('2023-01-01',periods=len(c)))
    df.iloc[580,df.columns.get_loc('Volume')]=80_000_000
    line=df.Close.ewm(span=224,adjust=False).mean().iloc[629]
    for i,price in ((630,line*1.01),(631,line*1.005),(632,line*1.02),(633,line*.97)):
        df.iloc[i,df.columns.get_loc('Close')]=price
        df.iloc[i,df.columns.get_loc('Open')]=price-.3
        df.iloc[i,df.columns.get_loc('High')]=price+.2
        df.iloc[i,df.columns.get_loc('Low')]=price-.6
    df.iloc[630,df.columns.get_loc('Volume')]=80_000_000
    df.iloc[632,df.columns.get_loc('Volume')]=80_000_000
    df.iloc[631,df.columns.get_loc('Low')]=line*.998
    f=features(df)
    f['baseline']=False
    f.iloc[600,f.columns.get_loc('baseline')]=True
    return df,f


class RiceBowlTests(unittest.TestCase):
    def test_sequence_has_real_old_decline_and_longer_base(self):
        df,f=cycle();b=BowlSeries(df,f)
        context=b.context(630)
        self.assertIsNotNone(context)
        self.assertGreaterEqual(context['drop_pct'],20)
        self.assertGreaterEqual(context['base_bars'],context['fall_bars'])
        self.assertGreaterEqual(context['base_bars'],60)

    def test_breakout_retest_and_rebreak_are_separate(self):
        df,f=cycle();b=BowlSeries(df,f)
        self.assertEqual(b.evaluate(630)['stage'],'bowl_breakout')
        self.assertEqual(b.evaluate(631)['stage'],'bowl_retest')
        self.assertEqual(b.evaluate(632)['stage'],'bowl_resume')
        self.assertFalse(b.evaluate(630)['support_confirmed'])
        self.assertTrue(b.evaluate(631)['support_confirmed'])

    def test_failed_224_support_is_not_kept_alive(self):
        df,f=cycle();self.assertIsNone(BowlSeries(df,f).evaluate(633))

    def test_later_third_position_does_not_require_256_order_today(self):
        df,f=cycle()
        self.assertFalse(f.baseline.iloc[631])
        self.assertIsNotNone(BowlSeries(df,f).evaluate(631))

    def test_256_that_appears_after_breakout_is_not_a_prior_link(self):
        df,f=cycle();f['baseline']=False
        f.iloc[632,f.columns.get_loc('baseline')]=True
        self.assertIsNone(BowlSeries(df,f).evaluate(630))

    def test_future_prices_do_not_repaint_an_earlier_pattern(self):
        df,f=cycle();expected=BowlSeries(df.iloc[:632],f.iloc[:632]).evaluate(631)
        changed=df.copy();changed.iloc[632:,:]*=5
        new_features=features(changed);new_features['baseline']=f.baseline
        self.assertEqual(expected,BowlSeries(changed,new_features).evaluate(631))

    def test_seed_uncertainty_and_short_history_do_not_claim_a_bowl(self):
        df,f=cycle();b=BowlSeries(df,f);b.seed_gap[631]=1
        self.assertIsNone(b.evaluate(631))
        self.assertIsNone(BowlSeries(df.iloc[:200],f.iloc[:200]).evaluate(199))

    def test_preparation_is_not_mislabeled_as_a_confirmed_third_position(self):
        df,f=cycle();b=BowlSeries(df,f);b.prepared[629]=True
        result=b.evaluate(629)
        self.assertIsNotNone(result);self.assertEqual(result['stage'],'bowl_prepare')
        self.assertFalse(result['support_confirmed']);self.assertIsNone(result['breakout_date'])
        now=datetime.fromisoformat(df.index[629].date().isoformat()+'T19:00:00+09:00')
        with patch('api.ma256.BowlSeries',return_value=b):
            self.assertIsNone(check_ma256({'code':'000001','name':'테스트'},df.iloc[:630],now=now))

    def test_short_v_rebound_without_a_long_base_is_rejected(self):
        c=np.r_[np.full(600,120.),np.linspace(120,80,10),np.linspace(80,130,10)]
        df=pd.DataFrame({'Close':c,'Open':c-.3,'High':c+.2,'Low':c-.6,'Volume':20_000_000.},
                        index=pd.bdate_range('2023-01-01',periods=len(c)))
        df.iloc[-2:,df.columns.get_loc('Volume')]=80_000_000
        f=features(df);f['baseline']=False;f.iloc[610,f.columns.get_loc('baseline')]=True
        b=BowlSeries(df,f)
        self.assertIsNone(b.evaluate(618));self.assertIsNone(b.evaluate(619))

    def test_no_decline_no_base_or_no_volume_cannot_qualify(self):
        df,f=cycle()
        for key in ('no_decline','no_volume'):
            changed=df.copy()
            if key=='no_decline':changed.iloc[490:630,changed.columns.get_loc('High')]=90
            else:changed['Volume']=20_000_000
            ff=features(changed);ff['baseline']=f.baseline
            self.assertIsNone(BowlSeries(changed,ff).evaluate(630),key)

    def test_real_historical_breakout_and_retest_reach_the_production_api(self):
        frozen=json.loads((Path(__file__).parent/'fixtures/rice_bowl_case.json').read_text(encoding='utf-8'))
        state=decode_state(frozen['003550'])
        df=pd.DataFrame(state['bars']).set_index('date');df.index=pd.to_datetime(df.index)
        stock={'code':'003550','name':'LG'}
        for day,stage in (('2024-09-03','bowl_breakout'),('2024-09-04','bowl_retest')):
            now=datetime.fromisoformat(day+'T19:00:00+09:00')
            result=check_ma256(stock,df,now=now)
            self.assertIsNotNone(result);self.assertEqual(result['stage'],stage)
            self.assertEqual(result['date'],day)
            self.assertTrue(result['watch_only'])
            text=ma256_messages({'results':[result],'failed':0})[0]
            self.assertIn('밥그릇 3번자리 관찰 후보',text)
            self.assertNotIn('256',text)
            self.assertIn('224EMA',text)
            self.assertEqual(check_ma256(stock,df.loc[:day],now=now),result)

    def test_korea_advanced_materials_first_pullback_and_rejection_cases(self):
        path=Path(__file__).resolve().parents[2]/'my_hts/docs/recommendation_case_study_202612/062970_candles.csv'
        if not path.exists():self.skipTest('Local frozen case study not available')
        candles=pd.read_csv(path,index_col='Date',parse_dates=True)
        frame=candles.loc[:'2026-03-31'].tail(1000)
        stock={'code':'062970','name':'한국첨단소재'}
        now=datetime.fromisoformat('2026-03-31T19:00:00+09:00')
        result=check_ma256(stock,frame,now=now)
        self.assertIsNotNone(result)
        self.assertEqual(result['stage'],'bowl_range_retest')
        self.assertEqual(result['range_high'],4379)
        self.assertFalse(result['support_confirmed'])
        full=candles.loc[frame.index[0]:].copy()
        full.loc['2026-04-01':,'Close']*=5
        self.assertEqual(check_ma256(stock,full,now=now),result)
        text=ma256_messages({'results':[result],'failed':0})[0]
        self.assertIn('지지 확인 전',text)
        self.assertIn('박스 상단 4,379원',text)

        for day,changes in (
            ('2026-03-31',{'Low':4250,'Close':4300}),
            ('2026-03-31',{'Low':4600}),
            ('2026-03-31',{'Volume':4_000_000}),
            ('2026-03-30',{'Low':4420}),
            ('2026-03-23',{'Volume':200_000}),
        ):
            changed=frame.copy()
            for column,value in changes.items():changed.loc[day,column]=value
            with self.subTest(day=day,changes=changes):
                self.assertIsNone(check_ma256(stock,changed,now=now))


if __name__=='__main__':unittest.main()
