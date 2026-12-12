"""Eligibility for recommendation scans, separate from chart lookup."""
from concurrent.futures import ThreadPoolExecutor
import re
from threading import Lock
from time import monotonic

import requests

MARKETS = ('KOSPI', 'KOSDAQ')
MIN_MARKET_CAP = 20_000_000_000
MIN_PRICE = 1_000
PAGE_SIZE = 100
_lock = Lock()
_cached = None


def _page(category, market, page):
    response = requests.get(f'https://m.stock.naver.com/api/stocks/{category}/{market}',
                            params={'page': page, 'pageSize': PAGE_SIZE}, timeout=(3, 8))
    response.raise_for_status()
    data = response.json()
    rows = data['stocks']
    total = data['totalCount']
    if (data['stockListCategoryType'] != market or data['stockListSortType'] !=
            {'marketValue': 'MARKET_VALUE', 'management': 'MANAGEMENT'}[category]
            or data['page'] != page or type(total) is not int or total < 0
            or not isinstance(rows, list) or len(rows) != max(0, min(PAGE_SIZE, total-(page-1)*PAGE_SIZE))):
        raise ValueError(f'Incomplete {market} {category} page {page}')
    return total, rows


def _number(value):
    try:
        return int(str(value).replace(',', ''))
    except ValueError:
        return -1


def eligible_stocks(rows, managed):
    selected = {}
    for row in rows:
        code = row.get('itemCode', '')
        name = row.get('stockName', '')
        market = (row.get('stockExchangeType') or {}).get('name')
        if (not re.fullmatch(r'[0-9A-Z]{6}', code) or not name or code in managed
                or market not in MARKETS or row.get('stockEndType') != 'stock'
                or re.search(r'스팩|\bSPAC\b|리츠(?:[0-9]+)?$', name, re.I)
                or (not code.endswith('0') and re.search(r'우(?:[0-9]+)?[BC]?$', name, re.I))
                or (row.get('tradeStopType') or {}).get('name') != 'TRADING'
                or row.get('tradableStatus') != 'tradable'
                or _number(row.get('marketValueRaw')) <= MIN_MARKET_CAP
                or _number(row.get('closePriceRaw')) < MIN_PRICE):
            continue
        selected[code] = {'code': code, 'name': name}
    return tuple(selected[code] for code in sorted(selected))


def _load():
    with ThreadPoolExecutor(max_workers=6) as pool:
        keys = [(category, market) for category in ('marketValue', 'management') for market in MARKETS]
        first = {key: pool.submit(_page, *key, 1) for key in keys}
        pages = {key: [job.result()] for key, job in first.items()}
        more = [(key, pool.submit(_page, *key, page)) for key, [(total, _)] in pages.items()
                for page in range(2, (total+PAGE_SIZE-1)//PAGE_SIZE+1)]
        for key, job in more:
            pages[key].append(job.result())
    for key, records in pages.items():
        # A shifting ranking can duplicate rows during pagination. Reject the
        # inconsistent snapshot instead of quietly scanning incomplete data.
        total = records[0][0]
        codes = {row['itemCode'] for _, rows in records for row in rows}
        if any(n != total for n, _ in records) or len(codes) != total:
            raise ValueError(f'Inconsistent {key} listing')
        if key[0] == 'marketValue' and total == 0:
            raise ValueError(f'Empty {key[1]} listing')
    managed = {row['itemCode'] for market in MARKETS for _, rows in pages['management', market] for row in rows}
    stocks = eligible_stocks((row for market in MARKETS for _, rows in pages['marketValue', market] for row in rows), managed)
    if not stocks:
        raise ValueError('No eligible stocks in the market listing')
    return stocks


def load_recommendation_universe():
    global _cached
    with _lock:
        if _cached is not None and monotonic()-_cached[0] < 60:
            return _cached[1]
        for attempt in range(2):
            try:
                stocks = _load()
                break
            except (requests.RequestException, ValueError, KeyError, TypeError):
                if attempt:
                    raise RuntimeError('추천 대상 조회 실패: 시총·거래 상태 목록을 확인하지 못했습니다.') from None
        _cached = monotonic(), stocks
        return stocks
