import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from api.auto_trendlines import automatic_drawings


class HistoricalDrawingAdapterTests(unittest.TestCase):
    def test_past_only_and_negative_rails_are_not_current_bot_levels(self):
        c=np.full(200,100.)
        df=pd.DataFrame(dict(Open=c,High=c+1,Low=c-1,Close=c,Volume=100),
                        index=pd.bdate_range('2020-01-01',periods=200))
        row=dict(start=10,end=100,anchor=10,start_price=100.,price=100.,slope=0.,
                 current=100.,role='support',scale='long',source='historical-extrema',
                 provisional=False,broken=False,draw_end=199,proposal_id=1)
        rows=[dict(row,draw_end=115),dict(row,proposal_id=2),
              dict(row,current=-10.,proposal_id=3)]
        with patch('api.auto_trendlines.build_hierarchy',return_value=rows):
            drawings=automatic_drawings(df)
        self.assertEqual([d['id'] for d in drawings],['auto_2'])


if __name__=='__main__':unittest.main()
