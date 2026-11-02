"""Distinguish unchanged-close non-trading placeholders from corrupt OHLC."""
import numpy as np


def candle_flags(df):
    values=df[['Open','High','Low','Close']].to_numpy(float)
    bad=(~np.isfinite(values)|(values<=0)).any(axis=1)
    bad|=df.High.to_numpy()<df[['Open','Close','Low']].max(axis=1).to_numpy()
    bad|=df.Low.to_numpy()>df[['Open','Close','High']].min(axis=1).to_numpy()
    volume=df.Volume.to_numpy() if 'Volume' in df else np.full(len(df),np.nan)
    ohl=df[['Open','High','Low']].to_numpy()
    flat=(ohl==df.Close.to_numpy()[:,None]).all(axis=1)
    neutral=((ohl==0).all(axis=1)|flat)&(volume==0)
    neutral&=np.isfinite(df.Close.to_numpy())&(df.Close.to_numpy()>0)
    neutral&=np.isclose(df.Close.to_numpy(),df.Close.shift(1).to_numpy(),rtol=0,atol=1e-8)
    return bad&~neutral,neutral


def working_candles(df):
    """Retain chart coordinates, but never use a non-trading row as an anchor.

    The reported close is only an internal placeholder for neighborhood math.
    No original price data is overwritten or saved.
    """
    bad,neutral=candle_flags(df)
    work=df.copy()
    for key in ('Open','High','Low'):
        work.loc[neutral,key]=work.loc[neutral,'Close']
    work.attrs['nontrading_dates']=set(df.attrs.get('nontrading_dates',set()))|{str(x.date()) for x in df.index[neutral]}
    return work,bad,neutral
