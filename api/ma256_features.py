"""Causal 256 features shared by live screening and historical validation.

All rolling comparisons exclude future bars. Thresholds are hypotheses, not
the creator's official scanner or calibrated probabilities.
"""
import numpy as np
import pandas as pd

FEATURE_VERSION='256-features-1'
SCREENER_VERSION='bowl-third-5'
SELECTED_POLICY='near5_quiet_contracted'
CURRENT_POLICY='256_bowl224_sequence'


def features(df,averages=None):
    c=df.Close.astype(float)
    e={n:c.ewm(span=n,adjust=False).mean() for n in (5,20,60)} if averages is None else averages
    e={n:s.reindex(df.index) for n,s in e.items()}
    five,twenty,sixty=(e[n] for n in (5,20,60))
    out=pd.DataFrame(index=df.index)
    for n in e:out['ema'+str(n)]=e[n]
    crossed=(five>twenty)&(five.shift(1)<=twenty.shift(1))
    position=pd.Series(np.arange(len(df),dtype=float),index=df.index)
    last_cross=position.where(crossed).ffill()
    bearish=(five<=twenty)&(twenty<sixty)
    last_bearish=bearish.shift(1).astype('boolean').where(crossed).ffill().fillna(False)
    out['cross_age']=position-last_cross
    out['cross_index']=last_cross
    out['baseline']=((out.cross_age<=2)&last_bearish&(twenty<five)&(five<sixty)
                     &(five>five.shift(1))&(twenty>=twenty.shift(1))&(c>twenty)&(position>=59)).fillna(False)
    out['gap5_pct']=(c/five-1)*100
    out['gap60_pct']=(c/sixty-1)*100
    out['spacing_pct']=(sixty/twenty-1)*100
    out['slope60_5']=(sixty/sixty.shift(5)-1)*100
    out['slope20_3']=(twenty/twenty.shift(3)-1)*100
    out['bearish_days']=bearish.shift(1).rolling(20,min_periods=20).sum()
    out['drawdown60']=(c/c.shift(1).rolling(60).max()-1)*100
    out['base_range10']=(df.High.shift(1).rolling(10).max()/df.Low.shift(1).rolling(10).min()-1)*100
    out['base_low_change']=(df.Low.rolling(5).min()/df.Low.shift(5).rolling(20).min()-1)*100
    out['volume_ratio']=df.Volume/df.Volume.shift(1).rolling(20).mean().replace(0,np.nan)
    out['impulse_volume3']=out.volume_ratio.rolling(3).max()
    out['value20']=(c*df.Volume).shift(1).rolling(20).mean()
    spread=(df.High-df.Low).replace(0,np.nan)
    out['close_position']=(c-df.Low)/spread
    out['bullish']=c>df.Open
    out['breakout10']=(c/df.High.shift(1).rolling(10).max()-1)*100
    out['daily_return']=(c/c.shift(1)-1)*100
    tr=pd.concat([df.High-df.Low,(df.High-c.shift(1)).abs(),(df.Low-c.shift(1)).abs()],axis=1).max(axis=1)
    out['atr_pct']=tr.rolling(14).mean()/c*100
    out['contract10']=out.spacing_pct/out.spacing_pct.shift(10).replace(0,np.nan)
    out['volume_peak10']=out.volume_ratio.shift(1).rolling(10).max()
    out['touch5']=(df.Low<=five.shift(1)*1.005)&(c>=five)
    out['touch20']=(df.Low<=twenty.shift(1)*1.005)&(c>=twenty)
    return out


def hypothesis_masks(f):
    """Small predeclared family; no per-symbol exceptions or top-N quota."""
    basic=(f.value20>=1_000_000_000)&f.gap5_pct.between(-1,3)&f.daily_return.between(-4,8)
    base=(f.spacing_pct<=12)&(f.slope60_5>=-3)&(f.bearish_days>=5)&(f.base_low_change>=-2)
    volume=(f.impulse_volume3>=1.5)
    close=(f.bullish)&(f.close_position>=.65)
    trigger=(f.breakout10>=-.5)
    quiet=(f.volume_ratio<=1)&(f.volume_peak10>=1.5)
    retest=(f.touch5)&(f.close_position>=.5)
    reversal=(f.bearish_days>=10)&(f.contract10<=1)&(f.gap60_pct.between(-8,1))
    return {
        'baseline':f.baseline,
        'liquid_near5':f.baseline&basic,
        'base_near5':f.baseline&basic&base,
        'volume_near5':f.baseline&basic&volume,
        'base_volume':f.baseline&basic&base&volume,
        'volume_strong_close':f.baseline&basic&volume&close,
        'base_volume_strong_close':f.baseline&basic&base&volume&close,
        'base_volume_breakout':f.baseline&basic&base&volume&trigger,
        'near5_retest':f.baseline&basic&retest,
        'near5_quiet_retest':f.baseline&basic&quiet&retest,
        'near5_contracted_retest':f.baseline&basic&reversal&retest,
        'near5_quiet_contracted':f.baseline&basic&reversal&quiet,
        'near5_flat60':f.baseline&basic&(f.slope60_5>=-1)&f.gap60_pct.between(-8,1),
    }
