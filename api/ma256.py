"""EMA-based 256-like reversal candidates; independent of manual trendlines.

This formalizes the discussed shape, not the creator's proprietary scan or a
claim of trading profitability. Last-bar intraday signals are provisional.
"""
import math
from datetime import datetime
from api.market_session import completed_daily_count
from api.market_session import KST
from api.ma256_features import features,hypothesis_masks,SCREENER_VERSION,SELECTED_POLICY
from api.rice_bowl import BowlSeries


def check_ma256_baseline(stock,df,now=None,averages=None):
    cutoff=df.attrs.get('last_invalid_date')
    if cutoff is not None:df=df.iloc[df.index.searchsorted(cutoff,side='right'):]
    if len(df)<60:return None
    close=df.Close.astype(float)
    if not all(math.isfinite(v) and v>0 for v in close):raise ValueError('Invalid EMA input')
    if averages is None:
        averages={n:close.ewm(span=n,adjust=False).mean() for n in (5,20,60)}
    else:
        averages={n:averages[n].reindex(df.index) for n in (5,20,60)}
        if any(not all(math.isfinite(v) and v>0 for v in s) for s in averages.values()):
            raise ValueError('Invalid cached EMA input')
    five,twenty,sixty=(averages[n] for n in (5,20,60))
    crosses=(five>twenty)&(five.shift(1)<=twenty.shift(1))
    recent=[i for i in range(max(1,len(df)-3),len(df)) if crosses.iloc[i]]
    if not recent:return None
    cross=recent[-1]
    if not five.iloc[cross-1]<=twenty.iloc[cross-1]<sixty.iloc[cross-1]:return None
    if not twenty.iloc[-1]<five.iloc[-1]<sixty.iloc[-1]:return None
    if not (five.iloc[-1]>five.iloc[-2] and twenty.iloc[-1]>=twenty.iloc[-2]):return None
    price=float(close.iloc[-1])
    if price<=twenty.iloc[-1]:return None
    gap5=(price/float(five.iloc[-1])-1)*100
    return dict(code=stock['code'],name=stock['name'],date=str(df.index[-1].date()),
                current_price=price,ema5=float(five.iloc[-1]),ema20=float(twenty.iloc[-1]),
                ema60=float(sixty.iloc[-1]),cross_date=str(df.index[cross].date()),
                cross_age=len(df)-1-cross,gap5_pct=gap5,
                gap60_pct=(price/float(sixty.iloc[-1])-1)*100,
                kind='pullback' if -1<=gap5<=5 else 'extended',
                provisional=completed_daily_count(df,now)<len(df))


def check_ma256_v2(stock,df,now=None,averages=None):
    """Conservative watchlist, not a calibrated buy-probability model."""
    cutoff=df.attrs.get('last_invalid_date')
    if cutoff is not None:df=df.iloc[df.index.searchsorted(cutoff,side='right'):]
    if len(df)<120:return None
    if averages is None:
        averages={n:df.Close.astype(float).ewm(span=n,adjust=False).mean() for n in (5,20,60)}
    result=check_ma256_baseline(stock,df,now=now,averages=averages)
    if result is None:return None
    f=features(df,averages=averages)
    if not bool(hypothesis_masks(f)[SELECTED_POLICY].iloc[-1]):return None
    r=f.iloc[-1]
    support=bool(r.touch5 and r.close_position>=.5)
    result.update(screener_version='256-selective-2',policy=SELECTED_POLICY,
                  stage='support_retest' if support and not result['provisional'] else 'watch',
                  watch_only=True,volume_ratio=float(r.volume_ratio),
                  prior_volume_peak=float(r.volume_peak10),average_value20=float(r.value20),
                  spacing_contract=float(r.contract10),bearish_days=int(r.bearish_days),
                  support_touch=bool(r.touch5),close_position=float(r.close_position))
    return result


def check_ma256(stock,df,now=None,averages=None):
    """A third-position bowl event with a prior short-term reversal."""
    now=now or datetime.now(KST)
    if now.tzinfo is None:raise ValueError('Aware evaluation time required')
    df=df.loc[df.index.date<=now.astimezone(KST).date()]
    cutoff=df.attrs.get('last_invalid_date')
    if cutoff is not None:df=df.iloc[df.index.searchsorted(cutoff,side='right'):]
    if len(df)<320:return None
    f=features(df,averages=averages)
    bowl=BowlSeries(df,f)
    pattern=bowl.evaluate(len(df)-1)
    if pattern is None or pattern['stage']=='bowl_prepare':return None
    r=f.iloc[-1];i=pattern.pop('prior256_index')
    provisional=completed_daily_count(df,now)<len(df)
    result=dict(code=stock['code'],name=stock['name'],date=str(df.index[-1].date()),
        current_price=float(df.Close.iloc[-1]),ema5=float(r.ema5),ema20=float(r.ema20),ema60=float(r.ema60),
        cross_date=str(df.index[int(f.cross_index.iloc[i])].date()),
        cross_age=len(df)-1-int(f.cross_index.iloc[i]),gap5_pct=float(r.gap5_pct),gap60_pct=float(r.gap60_pct),
        kind='pullback',provisional=provisional,screener_version=SCREENER_VERSION,
        policy='256_bowl224_sequence',watch_only=True,**pattern)
    result.update(volume_ratio=float(r.volume_ratio),prior_volume_peak=float(r.volume_peak10),
                  average_value20=float(r.value20),spacing_contract=float(r.contract10),
                  bearish_days=int(r.bearish_days),close_position=float(r.close_position))
    if provisional:result['support_confirmed']=False
    return result


def ma256_messages(scan,show_summary=True):
    """Whole stock blocks; the Telegram transport applies its final limit."""
    header='밥그릇 3번자리 관찰 후보\n'
    if scan.get('universe')=='full_catalog':
        header+=f"전체 목록 {scan['total']:,}종목 검색 · 최신 봉 미확인 {scan.get('stale_symbols',0)}종목 제외\n"
    elif scan.get('universe')=='eligible_stocks':
        header+=f"검색 대상 {scan['total']:,}종목 · 최신 봉 미확인 {scan.get('stale_symbols',0)}종목 제외\n"
    if show_summary:
        header+=f"선별 {len(scan['results'])}종목 · 눌림 지지 확인 {sum(bool(r.get('support_confirmed')) or r.get('stage')=='support_retest' for r in scan['results'])}종목\n"
    footer='\n※ 관찰 후보이며 매수 신호가 아닙니다. 상승확률·수익성은 검증되지 않았습니다.'
    if scan['failed']:footer+=f"\n시세·분석 확인 실패 {scan['failed']}종목"
    pages=[];body=''
    for i,r in enumerate(scan['results'],1):
        labels={'bowl_breakout':'224일선 돌파 · 눌림 확인 전',
                'bowl_retest':'224일선 돌파 후 눌림 지지',
                'bowl_range_retest':'갭 돌파 후 박스 상단 첫 눌림 · 지지 확인 전',
                'bowl_resume':'224일선 지지 후 재돌파'}
        kind=labels.get(r.get('stage'),'눌림 지지 확인 대기')
        if r.get('stage')=='support_retest':kind='눌림 지지 확인 · 추가 관찰'
        if r['provisional']:kind+=' · 장중 미확정'
        block=(f"\n────────────\n{i}. {r['name']} ({r['code']})\n{kind}\n"
               f"기준 {r['date']} · {'장중 예비 신호' if r['provisional'] else '마감 일봉 기준'}\n"
               f"현재가 {r['current_price']:,.0f}원 · 5EMA 대비 {r['gap5_pct']:+.1f}%\n"
               f"5EMA {r['ema5']:,.0f} / 20EMA {r['ema20']:,.0f} / 60EMA {r['ema60']:,.0f}\n"
               f"5일선·20일선 상향 교차 {r['cross_date']}\n")
        if 'long_ema224' in r:
            block+=f"224EMA {r['long_ema224']:,.0f}원 · 현재가 차이 {r['gap224_pct']:+.1f}%\n"
            block+=f"앞선 하락 후 {r['base_bars']}거래일 바닥 다짐 확인\n"
        if 'volume_ratio' in r:
            label='장중 누적 거래량' if r['provisional'] else '현재 거래량'
            block+=f"{label} · 20일 평균의 {r['volume_ratio']:.2f}배\n"
        if r['provisional']:
            block+='장중 예비 후보: 거래량 감소와 지지 여부는 마감 후 다시 확인합니다.\n'
        elif r.get('stage')=='bowl_breakout':
            block+='돌파 직후입니다. 이후 224일선 부근에서 지지가 이어지는지 살펴보세요.\n'
        elif r.get('stage') not in {'support_retest','bowl_retest','bowl_resume','bowl_range_retest'}:
            block+='5일선 부근에서 가격이 버티는지 추가로 확인할 단계입니다.\n'
        if r.get('stage')=='bowl_range_retest':
            block+=f"돌파한 박스 상단 {r['range_high']:,.0f}원 · 이 가격 위에서 버티는지 살펴보세요.\n"
        if r.get('fetched_at'):
            block+=f"시세 조회 {r['fetched_at'][5:16].replace('T',' ')} KST\n"
        if r.get('stage')!='bowl_range_retest':
            if r['gap60_pct']>=0:block+='현재 60EMA 위: 다음 저항과 과열 여부를 확인하세요.\n'
            else:block+='현재 60EMA 아래: 위쪽 저항과 20EMA 유지 여부를 확인하세요.\n'
        if body and len(header+body+block+footer)>3300:
            pages.append(header+body+footer);body=''
        body+=block
    if body:pages.append(header+body+footer)
    return pages
