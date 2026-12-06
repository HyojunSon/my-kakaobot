"""Bounded instance-local cache of automatic geometry, never live quotes."""
import copy
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from api.market_session import completed_daily_count

LIMIT = 128
TTL = 36 * 3600
DIRECTORY = Path(tempfile.gettempdir()) / 'kakaobot-auto-lines-v1'
_memory = OrderedDict()
_guard = threading.Lock()
_flights = [threading.Lock() for _ in range(64)]
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def engine_version():
    digest = hashlib.sha256(b'completed-daily-bars-v2')
    for name in ('auto_trendlines.py','candle_quality.py','parallel_review.py',
                 'structural_context.py','structure_selection.py','market_session.py'):
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


def completed_frame(df, now=None):
    # Keep today's changing bar for prices/rendering, not geometry selection.
    stop = completed_daily_count(df, now)
    if stop < len(df):
        return df.iloc[:stop].copy()
    return df


def cache_key(symbol, df):
    import pandas as pd
    values = df[['Open','High','Low','Close','Volume']].astype(float)
    digest = hashlib.sha256(engine_version().encode())
    digest.update(symbol.encode())
    digest.update(pd.util.hash_pandas_object(values, index=True).values.tobytes())
    digest.update(str(df.attrs.get('last_invalid_date')).encode())
    digest.update(json.dumps(sorted(df.attrs.get('nontrading_dates',set()))).encode())
    return digest.hexdigest()


def _read(key):
    now = time.time()
    with _guard:
        item = _memory.get(key)
        if item and now-item[0] < TTL:
            _memory.move_to_end(key)
            return copy.deepcopy(item[1])
        _memory.pop(key, None)
    try:
        item = json.loads((DIRECTORY/(key+'.json')).read_text(encoding='utf-8'))
        if item['key'] == key and 0 <= now-item['time'] < TTL and isinstance(item['drawings'],list):
            _remember(key,item['drawings'],item['time'])
            return copy.deepcopy(item['drawings'])
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return None


def _remember(key, drawings, created):
    with _guard:
        _memory[key] = (created,copy.deepcopy(drawings))
        _memory.move_to_end(key)
        while len(_memory)>LIMIT:
            _memory.popitem(last=False)


def _write(key, drawings):
    created = time.time()
    _remember(key,drawings,created)
    temporary = None
    try:
        DIRECTORY.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=DIRECTORY,delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(dict(key=key,time=created,drawings=drawings),stream,ensure_ascii=False)
        os.replace(temporary,DIRECTORY/(key+'.json'))
        files = sorted(DIRECTORY.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)
        for old in files[LIMIT:]:
            old.unlink(missing_ok=True)
    except OSError:
        logger.warning('Automatic line disk cache unavailable')
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def cached_drawings(symbol, df, compute):
    frame = completed_frame(df)
    if len(frame)<100:
        return []
    key = cache_key(symbol,frame)
    result = _read(key)
    if result is not None:
        logger.info('auto_lines symbol=%s cache=hit',symbol)
        return result
    # Concurrent message/image requests for one frame calculate it only once.
    with _flights[int(key[:8],16)%len(_flights)]:
        result = _read(key)
        if result is not None:
            return result
        started = time.perf_counter()
        result = compute(frame)
        _write(key,result)
        logger.info('auto_lines symbol=%s cache=miss compute_ms=%.1f',symbol,
                    (time.perf_counter()-started)*1000)
        return copy.deepcopy(result)
