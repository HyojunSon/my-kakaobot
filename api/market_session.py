"""Which supplied KRX regular-session daily bars have finished in KST."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
REGULAR_CLOSE = time(15,30)


def completed_daily_count(df, now=None):
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        raise ValueError('An aware evaluation time is required')
    now = now.astimezone(KST)
    stop = len(df)
    # Old last rows (weekends, holidays, pre-open, suspended stocks) are
    # finished regardless of today's clock. Never confirm future-dated rows.
    while stop and df.index[stop-1].date() > now.date():
        stop -= 1
    if stop and df.index[stop-1].date() == now.date():
        close = datetime.combine(now.date(),REGULAR_CLOSE,KST)
        # A source with a known exceptional session can supply its actual
        # close as an aware datetime, without changing the regular rule.
        close = df.attrs.get('session_close',close)
        if now < close:
            stop -= 1
    return stop
