import copy
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from api.auto_trendlines import automatic_drawings, AUTO_WARNING
from api.chart_service import chart_data
from api.chart_analysis import analyze_chart
from api.index import chart_response
from api.chart_service import render_chart


class AutomaticAnalysisTests(unittest.TestCase):
    def candles(self):
        x=np.arange(900);c=100+x*.025+12*np.cos(x/30)
        return pd.DataFrame(dict(Open=c,High=c+2,Low=c-2,Close=c,Volume=1000),
                            index=pd.bdate_range('2020-01-01',periods=len(x)))

    def test_manual_lines_take_priority_and_snapshot_stays_unchanged(self):
        lines=[dict(type='horizontal',price=100)]
        snap=dict(drawings={'TEST':lines});original=copy.deepcopy(snap)
        with patch('api.chart_service.fetch_candles',return_value=self.candles()),patch('api.auto_trendlines.automatic_drawings') as auto:
            df,drawings=chart_data(dict(code='TEST'),snap)
        auto.assert_not_called();self.assertEqual(drawings,lines)
        self.assertFalse(df.attrs['automatic_analysis']);self.assertEqual(snap,original)

    def test_absent_and_empty_manual_data_generate_lines_and_warning(self):
        for snap in ({'drawings':{}},{'drawings':{'TEST':[]}}):
            with patch('api.chart_service.fetch_candles',side_effect=lambda *a,**kw:self.candles()) as fetch:
                df,lines=chart_data(dict(code='TEST'),snap)
                self.assertTrue(lines);self.assertTrue(all(d['automatic'] for d in lines))
                text=analyze_chart(dict(code='TEST',name='Test'),snap)
                self.assertIn(AUTO_WARNING,text)
                self.assertEqual(fetch.call_args.kwargs['count'],3000)

    def test_bad_candle_and_provider_removed_bad_candle_cut_off_history(self):
        df=self.candles();df.iloc[400,df.columns.get_loc('Low')]=0
        self.assertTrue(automatic_drawings(df))
        self.assertTrue(all(d['start_date']>str(df.index[400].date()) for d in automatic_drawings(df)))
        df=df.drop(df.index[400]);df.attrs['last_invalid_date']=df.index[-10]
        self.assertEqual(automatic_drawings(df),[])

    def test_failed_or_insufficient_analysis_still_warns(self):
        stock=dict(code='TEST',name='Test');snap=dict(drawings={})
        with patch('api.index.analyze_chart',side_effect=ValueError('unavailable')):
            response=chart_response(stock,snap,'https://example.com/chart.png')
        self.assertIn(AUTO_WARNING,str(response))
        self.assertLessEqual(len(response['template']['outputs']),3)
        with patch('api.chart_service.fetch_candles',return_value=self.candles().iloc[-50:]):
            self.assertIn(AUTO_WARNING,analyze_chart(stock,snap))

    def test_auto_image_and_response_use_generated_drawings(self):
        stock=dict(code='TEST',name='자동 분석 시험');snap=dict(drawings={})
        with patch('api.chart_service.fetch_candles',side_effect=lambda *a,**k:self.candles()):
            png=render_chart(stock,snap)
            response=chart_response(stock,snap,'https://example.com/chart.png')
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        outputs=response['template']['outputs']
        self.assertLessEqual(len(outputs),3)
        self.assertIn(AUTO_WARNING,'\n'.join(x['simpleText']['text'] for x in outputs if 'simpleText' in x))


if __name__=='__main__':unittest.main()
