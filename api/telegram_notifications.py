"""KRX-session scheduled recommendations using the existing recommendation scan."""
import hashlib
import logging
import os
import re
import time
from datetime import datetime
from functools import lru_cache
from threading import Lock
from zoneinfo import ZoneInfo
import requests
from api.notification_store import DeliveryStateError, NotificationStore

logger=logging.getLogger(__name__)
KST=ZoneInfo('Asia/Seoul')
SLOTS={'1430':(14,30),'1900':(19,0)}
SLOT_TARGETS={'1430':(15,0),'1900':(19,30)}
_calendar_lock = Lock()


@lru_cache(maxsize=4)
def _session_dates(year):
    import exchange_calendars as calendars
    calendar = calendars.get_calendar('XKRX', start=f'{year-1}-01-01', end=f'{year+1}-12-31')
    return frozenset(calendar.sessions.date)


def is_trading_day(day):
    if day.weekday() >= 5:
        return False
    # lru_cache can build the same missing entry in multiple threads. The
    # calendar builder mutates shared holiday data, so serialize creation.
    with _calendar_lock:
        sessions = _session_dates(day.year)
    return day in sessions


class TelegramDeliveryError(RuntimeError):
    def __init__(self,ambiguous=False,http_status=None):
        message='Telegram delivery uncertain' if ambiguous else 'Telegram delivery rejected'
        if http_status is not None:
            message+=f' (HTTP {http_status})'
        super().__init__(message)
        self.ambiguous=ambiguous


def send_message(bot_token,chat_id,text,timeout=8):
    # Do not raise/log requests exceptions: their URL contains the bot token.
    try:
        response=requests.post(f'https://api.telegram.org/bot{bot_token}/sendMessage',
            json={'chat_id':chat_id,'text':text,'link_preview_options':{'is_disabled':True}},
            timeout=(2,timeout),allow_redirects=False)
    except requests.ConnectTimeout:
        raise TelegramDeliveryError(False) from None
    except requests.RequestException:
        raise TelegramDeliveryError(True) from None
    try:body=response.json()
    except ValueError:raise TelegramDeliveryError(True) from None
    if response.status_code==200 and body.get('ok') is True:
        message_id=body.get('result',{}).get('message_id')
        if isinstance(message_id,int):return message_id
        raise TelegramDeliveryError(True)
    raise TelegramDeliveryError(response.status_code>=500 or response.status_code==200,
                                http_status=response.status_code)


def split_telegram_text(text,limit=4096):
    """Telegram counts UTF-16 units; never split a Unicode code point."""
    chunks=[];current='';units=0
    for line in text.splitlines(keepends=True):
        count=len(line.encode('utf-16-le'))//2
        if current and units+count>limit:
            chunks.append(current.rstrip());current='';units=0
        if count<=limit:
            current+=line;units+=count
        else:
            for char in line:
                count=len(char.encode('utf-16-le'))//2
                if units+count>limit:
                    chunks.append(current.rstrip());current='';units=0
                current+=char;units+=count
    if current.strip():chunks.append(current.rstrip())
    return chunks


def notification_messages(scan,slot,now):
    from api.recommendations import recommendation_pages
    from api.ma256 import ma256_messages
    prefix=f"손형머니MTS · {slot[:2]}:{slot[2:]} 정기 추천\n실행 {now:%Y-%m-%d %H:%M} KST\n\n"
    messages=[]
    if scan['results']:
        messages.extend(text for body,stocks in recommendation_pages(scan,max_chars=3400)
                        for text in split_telegram_text(prefix+'【추세선 기반 추천】\n'+body))
    ma=scan.get('ma256',{'results':[],'failed':0})
    if ma['results']:
        messages.extend(text for body in ma256_messages(ma)
                        for text in split_telegram_text(prefix+body))
    if messages and (scan['failed'] or ma['failed']):
        messages[-1]+=f"\n검색 누락: 추세선 {scan['failed']}종목 / 밥그릇 3번자리 {ma['failed']}종목. 전체 검색 결과가 아닐 수 있습니다."
        messages=[part for message in messages for part in split_telegram_text(message)]
    return messages


def telegram_settings():
    token=os.environ.get('TELEGRAM_BOT_TOKEN','').strip()
    chat=os.environ.get('TELEGRAM_CHAT_ID','').strip()
    errors=[]
    for name,value,pattern in (
        ('TELEGRAM_BOT_TOKEN',token,r'\d+:[A-Za-z0-9_-]+'),
        ('TELEGRAM_CHAT_ID',chat,r'-?\d+|@[A-Za-z0-9_]{5,}'),
    ):
        if not value:
            errors.append(f'{name} is missing')
        elif not re.fullmatch(pattern,value):
            errors.append(f'{name} has an invalid format')
    if errors:
        raise ValueError('. '.join(errors))
    return token,chat


def in_slot_window(slot,now):
    hour,minute=SLOTS[slot]
    scheduled=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
    return scheduled<=now


def slot_target(slot,now):
    hour,minute=SLOT_TARGETS[slot]
    return now.replace(hour=hour,minute=minute,second=0,microsecond=0)


def send_streamed_candidate(slot,day,candidate,now=None):
    """Deliver one candidate and keep durable per-symbol delivery state."""
    from api.ma256 import ma256_messages
    now=(now or datetime.now(KST)).astimezone(KST)
    if now.date()<day or (now.date()==day and not in_slot_window(slot,now)):
        return 'outside_slot_window'
    token,chat=telegram_settings()
    recipient=hashlib.sha256(chat.encode()).hexdigest()[:16]
    store=NotificationStore()
    key=f'{day}:{slot}:{recipient}:256:{candidate["code"]}'
    if not store.claim(key):return store.row['status']
    outbound=False
    try:
        prepared=store.row.get('messages') or []
        if not prepared or (store.row['next_part']==0 and '256형 · 밥그릇' in prepared[0]):
            body=ma256_messages({'results':[candidate],'failed':0},show_summary=False)[0]
            store.prepare([f'손형머니MTS · {day} {slot[:2]}:{slot[2:]} 검색 진행 중\n\n'+body])
        if store.row['next_part']==0:
            store.start_part()
            outbound=True
            message_id=send_message(token,chat,store.row['messages'][0])
            store.acknowledge(message_id)
            outbound=False
        store.finish()
        return 'sent'
    except Exception as error:
        ambiguous=error.ambiguous if isinstance(error,TelegramDeliveryError) else outbound
        try:store.fail(uncertain=ambiguous)
        except Exception:pass
        raise RuntimeError('Bowl candidate delivery could not be confirmed') from None


def run_notification(slot,now=None,delivery_budget=50,trend_only=False,eligible_codes=None):
    now=(now or datetime.now(KST)).astimezone(KST)
    if slot not in SLOTS:raise ValueError('Unknown notification slot')
    # A delayed invocation can still deliver the results for this session.
    if not in_slot_window(slot,now):
        return {'status':'skipped','reason':'outside_slot_window'}
    if not is_trading_day(now.date()):
        return {'status':'skipped','reason':'market_closed'}
    bot_token,chat_id=telegram_settings()
    recipient=hashlib.sha256(chat_id.encode()).hexdigest()[:16]
    key=f'{now.date()}:{slot}:{recipient}'
    store=NotificationStore()
    if not store.claim(key):return {'status':'skipped','reason':store.row['status']}
    # Never resume an older partial delivery containing broad legacy signals.
    prepared=store.row.get('messages') or []
    if any('【256형 선별 관찰후보】' in message or (trend_only and '밥그릇 3번자리 관찰 후보' in message)
           or '【256형 기반 추천】' in message or '256형 이평선 전환 후보' in message
           or '256형 선별 관찰 후보 · EMA 5/20/60' in message for message in prepared):
        store.fail(uncertain=True)
        return {'status':'skipped','reason':'retired_256_policy_requires_review'}
    outbound=False
    deadline=time.monotonic()+delivery_budget
    stage='load prepared messages'
    try:
        if store.row.get('messages') is None:
            from api.chart_service import load_snapshot
            from api.recommendations import scan_recommendations
            from api.market_worker import cached_market_scan
            # Never fetch the entire market inside a Vercel invocation.
            stage='read market scan'
            ma_scan=None if trend_only else cached_market_scan(slot,now)
            stage='load HTS drawings'
            snapshot=load_snapshot()
            stage='scan trendline recommendations'
            scan=scan_recommendations(snapshot,time_budget=30,eligible_codes=eligible_codes)
            if ma_scan is not None:scan['ma256']=ma_scan
            # An all-failed scan is an error, never a successful empty result.
            ma=scan.get('ma256',{'results':[],'failed':0})
            if not scan['results'] and not ma['results'] and (scan['failed'] or ma['failed']):
                logger.warning('recommendation_scan_no_results trend_failed=%d bowl_failed=%d',
                               scan['failed'],ma['failed'])
                raise RuntimeError('Quote requests failed with no confirmed candidates')
            stage='prepare notification messages'
            messages=notification_messages(scan,slot,now)
            store.prepare(messages)
        messages=store.row['messages']
        last_send=None
        while store.row['next_part']<len(messages):
            stage='start Telegram message'
            if last_send is not None:
                time.sleep(max(0,1.05-(time.monotonic()-last_send)))
            remaining=deadline-time.monotonic()
            if remaining<12:raise RuntimeError('Notification execution budget exhausted')
            part=store.row['next_part']
            store.start_part()
            remaining=deadline-time.monotonic()
            if remaining<=3:raise RuntimeError('Notification execution budget exhausted')
            outbound=True
            stage='send Telegram message'
            message_id=send_message(bot_token,chat_id,messages[part],timeout=min(8,remaining-2))
            last_send=time.monotonic()
            stage='record Telegram acknowledgement'
            store.acknowledge(message_id)
            outbound=False
        stage='finish notification delivery'
        store.finish()
        logger.info('telegram_notification slot=%s status=%s parts=%d',slot,store.row['status'],len(messages))
        return {'status':store.row['status'],'parts':len(messages)}
    except TelegramDeliveryError as error:
        try:store.fail(uncertain=error.ambiguous)
        except Exception:pass
        # Surface a safe exception to the scheduler; never expose the bot URL.
        raise RuntimeError(str(error)) from None
    except Exception as error:
        try:store.fail(uncertain=outbound)
        except Exception:pass
        if isinstance(error,DeliveryStateError):
            raise RuntimeError(f'{stage}: {error}') from None
        raise RuntimeError(f'Scheduled recommendation failed at {stage} ({type(error).__name__})') from None
