import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo
import pandas as pd
from api.market_session import completed_daily_count
from api.recommendations import check_symbol

KST=ZoneInfo('Asia/Seoul')


class CompletedDailyBarTests(unittest.TestCase):
    def setUp(self):
        self.df=pd.DataFrame({'Close':102.,'Low':101.},
                             index=pd.bdate_range(end='2026-12-04',periods=41))
        self.df.iloc[-2]=[100.3,100.]
        self.df.iloc[-1]=[101.,100.]
        self.stock={'code':'TEST','name':'Test'}
        self.line=dict(type='trendline',start_date=str(self.df.index[0].date()),
                       end_date=str(self.df.index[1].date()),start_price=100.,end_price=100.)

    def result(self,now):
        with patch('api.recommendations.completed_daily_count',
                   side_effect=lambda df:completed_daily_count(df,now)):
            return check_symbol(self.stock,[self.line],df=self.df)[0]

    def test_session_boundary_in_korean_time(self):
        before=datetime(2026,12,4,15,29,59,tzinfo=KST)
        close=datetime(2026,12,4,15,30,tzinfo=KST)
        self.assertEqual(completed_daily_count(self.df,before),40)
        self.assertEqual(completed_daily_count(self.df,close),41)
        self.assertEqual(completed_daily_count(self.df,close.astimezone(timezone.utc)),41)

    def test_live_bar_does_not_confirm_a_bounce(self):
        r=self.result(datetime(2026,12,4,12,tzinfo=KST))
        self.assertEqual(r['support_status'],'awaiting_confirmation')
        self.assertEqual(r['support_tests'],0)

    def test_finished_latest_bar_confirms_bounce_and_date(self):
        r=self.result(datetime(2026,12,4,15,30,tzinfo=KST))
        self.assertEqual(r['support_status'],'confirmed')
        self.assertEqual(r['last_support_date'],'2026-12-04')
        self.assertEqual(r['support_age_sessions'],0)

    def test_weekend_and_next_preopen_include_previous_close(self):
        for now in (datetime(2026,12,5,12,tzinfo=KST),datetime(2026,12,7,8,tzinfo=KST)):
            with self.subTest(now=now):
                self.assertEqual(completed_daily_count(self.df,now),41)
                self.assertEqual(self.result(now)['support_status'],'confirmed')

    def test_latest_confirmed_break_resets_old_support(self):
        for i in (10,20):self.df.iloc[i]=[100.3,100.]
        self.df.iloc[-2]=[102.,101.]
        self.df.iloc[-1]=[99.,98.5]
        self.assertIsNotNone(self.result(datetime(2026,12,4,12,tzinfo=KST)))
        self.assertIsNone(self.result(datetime(2026,12,5,12,tzinfo=KST)))

    def test_future_dated_rows_are_never_confirmation(self):
        self.df.loc[pd.Timestamp('2026-12-07')]=[105.,104.]
        self.assertEqual(completed_daily_count(self.df,datetime(2026,12,5,12,tzinfo=KST)),41)

    def test_known_exceptional_close_can_override_regular_hours(self):
        self.df.attrs['session_close']=datetime(2026,12,4,16,30,tzinfo=KST)
        self.assertEqual(completed_daily_count(self.df,datetime(2026,12,4,16,tzinfo=KST)),40)
        self.assertEqual(completed_daily_count(self.df,datetime(2026,12,4,16,30,tzinfo=KST)),41)
