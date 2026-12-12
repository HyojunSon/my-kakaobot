import unittest
from unittest.mock import patch

from api.recommendation_universe import eligible_stocks
from api.recommendations import scan_recommendations


class EligibilityTests(unittest.TestCase):
    def test_only_eligible_common_shares_reach_the_quote_scan(self):
        base = dict(stockName='일반주', stockEndType='stock', stockExchangeType={'name': 'KOSPI'},
                    tradeStopType={'name': 'TRADING'}, tradableStatus='tradable',
                    marketValueRaw='20000000001', closePriceRaw='1000')
        changes = ({}, {'stockEndType': 'etf'}, {'stockEndType': 'etn'}, {},
                   {'tradeStopType': {'name': 'HALTED'}}, {'tradableStatus': 'halt'},
                   {'stockExchangeType': {'name': 'KONEX'}}, {'marketValueRaw': '20000000000'},
                   {'closePriceRaw': '999'}, {'marketValueRaw': None}, {'stockName': '테스트스팩'})
        rows = [dict(base, itemCode=f'{i:05d}0') | change for i, change in enumerate(changes, 1)]
        selected = eligible_stocks(rows, {'000040'})
        self.assertEqual([s['code'] for s in selected], ['000010'])
        snapshot = {'stocks': [{'code': row['itemCode'], 'name': row['stockName']} for row in rows],
                    'drawings': {row['itemCode']: [{'type': 'trendline'}] for row in rows}}
        with patch('api.recommendations.check_symbol', return_value=(None, 0, '2026-12-11')) as check:
            scan = scan_recommendations(snapshot, eligible_codes={s['code'] for s in selected})
        self.assertEqual(scan['total'], 1)
        check.assert_called_once()
        self.assertEqual(check.call_args.args[0]['code'], '000010')
