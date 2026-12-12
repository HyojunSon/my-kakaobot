"""Causal approximation of a 224-EMA bowl cycle, not an official scanner.

256 is a preparation signal; the later 224 breakout/retest does not require
today's 5/20/60 averages to remain in the old bearish-to-bullish order.
No claim about accumulation by particular investors is made from OHLCV.
"""
import numpy as np
from api.ma256_features import hypothesis_masks,SELECTED_POLICY

BOWL_PARAMETERS={
    'long_period':224,'minimum_bars':320,'base_window':80,'peak_window':60,
    'minimum_base':60,'minimum_drop_pct':20,'minimum_under_long_pct':10,
    'maximum_base_spread_pct':35,'minimum_below_fraction':.7,
    'maximum_base_volume_ratio':1.1,'maximum_seed_gap_pct':.5,
    'break_clearance_pct':.5,'break_lookback':20,'prior256_lookback':60,
    'maximum_close_break_pct':1,'maximum_extension_pct':5,
    'gap_retest_max_bars':10,'range_high_window':60,
    'minimum_advance_above_range_pct':20,'range_retest_tolerance_pct':2,
    'maximum_close_above_range_pct':8,
}


class BowlSeries:
    def __init__(self,df,f):
        self.df=df;self.f=f;self.index=df.index
        self.c=df.Close.to_numpy(float);self.o=df.Open.to_numpy(float)
        self.h=df.High.to_numpy(float);self.l=df.Low.to_numpy(float);self.v=df.Volume.to_numpy(float)
        self.long=df.Close.ewm(span=224,adjust=False).mean().to_numpy(float)
        alternate=df.Close.ewm(span=224,adjust=True).mean().to_numpy(float)
        self.seed_gap=np.abs(alternate/self.long-1)*100
        self.gap=(self.c/self.long-1)*100
        self.cross=np.zeros(len(df),dtype=bool)
        self.cross[1:]=(self.gap[1:]>=.5)&(self.gap[:-1]<.5)
        self.raw256=f.baseline.to_numpy(bool)
        self.prepared=hypothesis_masks(f)[SELECTED_POLICY].to_numpy(bool)
        self.clv=f.close_position.to_numpy(float)
        self.vr=f.volume_ratio.to_numpy(float)
        self.liquid=f.value20.to_numpy(float)>=1_000_000_000
        self.impulse=(self.vr>=1.5)&(self.c>self.o)&(self.clv>=.6)
        self._contexts={}

    def context(self,j):
        """Only observations strictly before anchor j define the old base."""
        if j not in self._contexts:self._contexts[j]=self._context(j)
        return self._contexts[j]

    def _context(self,j):
        if j<319 or self.seed_gap[j-1]>.5:return None
        b=j-80
        peak_start=max(223,b-60)
        if peak_start>=b:return None
        peak=peak_start+int(np.argmax(self.h[peak_start:b]))
        trough_start=peak+1
        trough_end=min(b+20,j)
        if trough_start>=trough_end:return None
        trough=trough_start+int(np.argmin(self.l[trough_start:trough_end]))
        fall=trough-peak;base=j-trough
        if base<60 or base<fall:return None
        drop=(1-self.l[trough]/self.h[peak])*100
        if drop<20 or self.l[trough]>self.long[trough]*.9:return None
        closes=self.c[trough:j]
        spread=(np.quantile(closes,.9)/np.quantile(closes,.1)-1)*100
        if spread>35:return None
        if np.mean(self.c[trough:j]<self.long[trough:j])<.7:return None
        # A base can shake, but a fresh, accelerating low is not stabilization.
        if self.l[j-20:j].min()<self.l[trough:trough+20].min()*.98:return None
        first=float(np.median(self.v[trough:trough+20]));last=float(np.median(self.v[j-20:j]))
        if first<=0:return None
        if not self.impulse[max(trough,j-80):j].any():return None
        if (self.long[j-1]/self.long[j-11]-1)*100 < -2:return None
        return {'peak_date':str(self.index[peak].date()),'trough_date':str(self.index[trough].date()),
                'base_start':str(self.index[trough].date()),'base_bars':base,'fall_bars':fall,
                'drop_pct':float(drop),'base_spread_pct':float(spread),
                'base_volume_ratio':last/first,'anchor':j,'trough_index':trough}

    def evaluate(self,i):
        if i<319 or not self.liquid[i] or self.seed_gap[i]>.5:return None
        # Look for a fresh third-position event first, then inspect phases 1/2.
        for j in np.flatnonzero(self.cross[max(319,i-20):i+1])+max(319,i-20):
            j=int(j);ctx=self.context(j)
            if ctx is None:continue
            links=np.flatnonzero(self.raw256[max(ctx['trough_index'],j-60):j])
            if not len(links):continue
            link=max(ctx['trough_index'],j-60)+int(links[-1])
            if ctx['base_volume_ratio']>BOWL_PARAMETERS['maximum_base_volume_ratio'] or not (
                self.vr[j]>=1.5 and self.clv[j]>=.6
            ):
                continue
            if np.any(self.c[j:i+1]<self.long[j:i+1]*.99):continue
            if not -1<=self.gap[i]<=5 or not -2<=self.f.gap5_pct.iloc[i]<=5:continue
            stage=None
            if i==j and self.vr[i]>=1.5 and self.clv[i]>=.6:stage='bowl_breakout'
            if i>j:
                touch=(self.l[i]<=self.long[i-1]*1.01 and self.l[i]>=self.long[i-1]*.97)
                if touch and self.c[i]>=self.long[i] and self.clv[i]>=.5:stage='bowl_retest'
                # A re-break uses a resistance that was fixed at an earlier
                # retest, never today's high or a future swing point.
                for t in range(j+1,i):
                    if (self.l[t]<=self.long[t-1]*1.01 and self.l[t]>=self.long[t-1]*.97
                            and self.c[t]>=self.long[t] and self.clv[t]>=.5):
                        pivot=float(self.h[j:t+1].max())*1.001
                        if self.c[i-1]<pivot<=self.c[i] and self.clv[i]>=.6 and self.vr[i]>=1.2:
                            stage='bowl_resume';break
            if stage:return self._result(i,stage,ctx,j,link)
        range_retest=self._range_retest(i)
        if range_retest is not None:return range_retest
        # The end of the base is preparation, never an already confirmed 3.
        if self.prepared[i] and -10<=self.gap[i]<.5:
            ctx=self.context(i)
            if ctx is not None and ctx['base_volume_ratio']<=BOWL_PARAMETERS['maximum_base_volume_ratio']:
                return self._result(i,'bowl_prepare',ctx,None,i)
        return None

    def _range_retest(self,i):
        p=BOWL_PARAMETERS
        shrinking_volume=0<self.v[i]<self.v[i-1] and self.vr[i]<=1
        if self.gap[i]<=p['maximum_extension_pct'] or not shrinking_volume:
            return None
        earliest=max(319,i-p['gap_retest_max_bars'])
        for j in np.flatnonzero(self.cross[earliest:i-1])+earliest:
            j=int(j)
            # A gap can follow an active approach even if the gap candle itself trades lightly.
            if not (self.o[j]>max(self.long[j-1],self.h[j-1]) and self.clv[j]>=.75):
                continue
            approach=slice(j-3,j)
            if not np.any((self.vr[approach]>=1.5)&(self.c[approach]>self.o[approach])&
                          (self.clv[approach]>=.5)&(self.h[approach]>=self.long[approach])):
                continue
            ctx=self.context(j)
            if ctx is None:continue
            links=np.flatnonzero(self.raw256[max(ctx['trough_index'],j-60):j])
            if not len(links):continue
            start=max(ctx['trough_index'],j-p['range_high_window'])
            ceiling=float(self.h[start:j].max())
            tolerance=p['range_retest_tolerance_pct']/100
            if self.c[j]<ceiling*(1+tolerance):continue
            if self.h[j:i].max()<ceiling*(1+p['minimum_advance_above_range_pct']/100):continue
            if np.any(self.l[j+1:i]<=ceiling*(1+tolerance)):continue
            if not ceiling*(1-tolerance)<=self.l[i]<=ceiling*(1+tolerance):continue
            if not ceiling<=self.c[i]<=ceiling*(1+p['maximum_close_above_range_pct']/100):continue
            link=max(ctx['trough_index'],j-60)+int(links[-1])
            return {**self._result(i,'bowl_range_retest',ctx,j,link),'range_high':ceiling}
        return None

    def _result(self,i,stage,ctx,breakout,link):
        return {**{k:v for k,v in ctx.items() if k not in {'anchor','trough_index'}},
                'stage':stage,'long_ema224':float(self.long[i]),'gap224_pct':float(self.gap[i]),
                'seed_gap_pct':float(self.seed_gap[i]),
                'breakout_date':None if breakout is None else str(self.index[breakout].date()),
                'prior256_date':str(self.index[link].date()),'prior256_index':int(link),
                'support_confirmed':stage in {'bowl_retest','bowl_resume'}}
