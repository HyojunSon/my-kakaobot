"""Structural origins and evidenced role reversals, with no symbol-specific fit."""
import numpy as np


def context_candidates(df, pool):
    n=len(df);c,h,l=(df[k].to_numpy(float) for k in ('Close','High','Low'))
    nontrading=df.attrs.get('nontrading_dates',set())
    pivots={}
    for role,v in [('support',l),('resistance',h)]:
        pts=[]
        for x in range(5,n-5):
            if str(df.index[x].date()) in nontrading:continue
            extreme=v[x-5:x+6].min() if role=='support' else v[x-5:x+6].max()
            if v[x]!=extreme:continue
            if pts and x-pts[-1]<5:continue
            pts.append(x)
        pivots[role]=pts
    proposals=[]
    # A dominant origin and subsequent counter-swings define the outer trend.
    # Preserve local phase rails separately; the latest pair cannot erase it.
    for role,v in [('resistance',h)]:
        confirmed=[x for x in pivots[role] if max(0,n-500)<=x<n-15]
        if not confirmed:continue
        a=(max if role=='resistance' else min)(confirmed,key=lambda x:v[x])
        if n-1-a<30:continue
        excursion=(v[a]/l[a:].min()-1 if role=='resistance' else h[a:].max()/v[a]-1)
        if excursion<.2:continue
        options=[]
        for b in pivots[role]:
            if b-a<20:continue
            slope=float((v[b]-v[a])/(b-a))
            if (role=='resistance' and slope>=0) or (role=='support' and slope<=0):continue
            x=np.arange(a,b+1);y=v[a]+slope*(x-a)
            if y.min()<=0:continue
            wrong=c[x]>y*1.035 if role=='resistance' else c[x]<y*.965
            if wrong.mean()>.15:continue
            if v[a]+slope*(n-1-a)<=0:continue
            options.append((b,slope))
        if not options:continue
        # Most recent valid counter-swing in the SAME outer phase; do not rank
        # all historical point pairs by how close they are to manual drawings.
        b,slope=max(options,key=lambda p:p[0])
        recent=np.arange(max(b,n-10),n);bound=v[a]+slope*(recent-a)
        broken=bool(np.mean(c[recent]>bound*1.035 if role=='resistance' else c[recent]<bound*.965)>=.8)
        proposals.append(dict(start=a,end=b,anchor=a,price=float(v[a]),start_price=float(v[a]),
                              slope=slope,current=float(v[a]+slope*(n-1-a)),points=[a,b],
                              touch_indices=[a,b],anchor_known=[a+5,b+5],known=b+5,draw_end=n-1,
                              role=role,kind=role,scale='medium',span=b-a,score=0.,contacts=2,reactions=0,
                              pair_id=None,provisional=True,broken=broken,source='dominant-phase-origin',
                              reason=['큰 변곡점에서 후속 반등·눌림을 연결한 바깥 추세'],rules='structural-context-v1'))
    # Distinct acceleration phases: a material impulse, a higher-low pullback,
    # and a subsequent new high confirm a rising structural rail. A later
    # break changes its meaning rather than deleting the completed phase.
    lows=[]
    for x in range(max(15,n-500),n-15):
        if str(df.index[x].date()) in nontrading:continue
        if l[x]!=l[x-15:x+16].min():continue
        if lows and x-lows[-1]<15:continue
        lows.append(x)
    phases=[]
    for j,b in enumerate(lows):
        for a in lows[max(0,j-3):j]:
            if b-a<20 or l[b]<l[a]*1.05:continue
            peak=float(h[a:b+1].max())
            if peak<l[a]*1.5 or peak<l[b]*1.15:continue
            later=np.flatnonzero(h[b+1:]>peak*1.05)
            if not len(later):continue
            slope=float((l[b]-l[a])/(b-a));x=np.arange(a,b+1);line=l[a]+slope*(x-a)
            if np.mean(c[x]<line*.965)>.15:continue
            known=max(b+15,b+1+int(later[0]))
            tail=np.arange(n-10,n);boundary=l[a]+slope*(tail-a)
            broken=bool(np.mean(c[tail]<boundary*.965)>=.8)
            phases.append(dict(start=a,end=b,anchor=a,price=float(l[a]),start_price=float(l[a]),
                                  slope=slope,current=float(l[a]+slope*(n-1-a)),points=[a,b],
                                  touch_indices=[a,b],anchor_known=[a+15,b+15],known=known,draw_end=n-1,
                                  role='support',kind='support',scale='medium',span=b-a,score=0.,
                                  contacts=2,reactions=1,pair_id=None,provisional=False,broken=broken,
                                  source='confirmed-impulse-pullback',rules='structural-context-v1',
                                  reason=['큰 상승 후 높은 저점 형성, 이후 전고점 경신으로 확인한 상승 구간']))
    # Explain the last established ascent into the dominant peak and the
    # separate recovery after it. Overlapping pairs inside one ascent are
    # alternative fits, not a collection of independent trend phases.
    peaks=[x for x in pivots['resistance'] if x>=max(0,n-500) and x<n-15]
    if peaks:
        peak=max(peaks,key=lambda x:h[x])
        for before in (True,False):
            group=[r for r in phases if (r['end']<=peak)==before]
            if group:proposals.append(max(group,key=lambda r:(r['end'],r['span'])))
    # Existing geometries can change roles. Require approach from the new
    # side and a confirmed subsequent hold; never relabel on one tiny crossing.
    candidates=[]
    for r in pool:
        if 'parallel-copy' in r['source']:continue
        new_role='support' if r['role']=='resistance' else 'resistance'
        v=l if new_role=='support' else h
        def line(x):return r['price']+r['slope']*(np.asarray(x)-r['anchor'])
        events=[]
        for x in pivots[new_role]:
            if x<=r['known'] or x<max(10,n-120):continue
            y=float(line(x))
            if y<=0 or abs(v[x]/y-1)>.035:continue
            prior=np.arange(x-10,x);after=np.arange(x+1,x+6)
            before=c[prior]>=line(prior) if new_role=='support' else c[prior]<=line(prior)
            held=c[after]>=line(after)*.965 if new_role=='support' else c[after]<=line(after)*1.035
            if before.mean()<.8 or held.mean()<.8:continue
            if not events or x-events[-1]>=10:events.append(x)
        if not events:continue
        current=float(line(n-1))
        if current<=0 or abs(current/c[-1]-1)>.1:continue
        tail=np.arange(n-5,n)
        active=c[tail]>=line(tail)*.965 if new_role=='support' else c[tail]<=line(tail)*1.035
        if active.mean()<.8:continue
        q={**r,'role':new_role,'kind':new_role,'original_role':r['role'],
           'source':'confirmed-role-reversal','validation_indices':events,'role_change_indices':events,
           'reactions':len(events),'provisional':False,'broken':False,
           'reason':['과거 기준선 돌파·이탈 후 반대편 접촉과 유지 확인']}
        # Distinct observed retests and a longer original structure, not a
        # display quota, decide which explanation of an event is strongest.
        candidates.append((len(events)+np.log1p(r['span'])/5,q))
    covered=set()
    for score,r in sorted(candidates,key=lambda p:p[0],reverse=True):
        events={(r['role'],x//10) for x in r['validation_indices']}
        if not events-covered:continue
        proposals.append(r);covered.update(events)
    return proposals
