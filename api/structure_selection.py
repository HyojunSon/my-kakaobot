"""Separate historical boundaries, active phases and reacting internal rails.

This is retrospective chart interpretation, not a causal trading backtest.
"""
import numpy as np


def internal_rails(df,pool,pivots):
    n=len(df);c,h,l=(df[k].to_numpy(float) for k in ('Close','High','Low'))
    points=sorted((x,role,float((l if role=='support' else h)[x]))
                  for role in ('support','resistance') for x,p in pivots[15,role] if p>=.08)
    candidates=[r for r in pool if r['source']=='historical-extrema' and r['current']>0]
    major={(x,role) for role in ('support','resistance') for x,p in pivots[60,role] if p>=.08}
    recent=[p for p in points if p[0]>=n-500 or (p[0],p[1]) in major]
    for i,(a,ar,ap) in enumerate(recent):
        for b,br,bp in recent[i+1:]:
            if ar==br or b-a<60:continue
            if a<n-500 and ((a,ar) not in major or (b,br) not in major or b-a<500):continue
            slope=(bp-ap)/(b-a);current=ap+slope*(n-1-a)
            if current<=0:continue
            candidates.append(dict(start=a,end=b,anchor=a,price=ap,start_price=ap,
                slope=slope,current=current,points=[a,b],known=b+15,
                anchor_known=[a+15,b+15],span=b-a,scale='medium',score=0.,
                role=br,kind=br,pair_id=None,provisional=False,broken=False))
    output=[]
    for r in candidates:
        visits=[];errors=[]
        def line(x):return r['price']+r['slope']*(np.asarray(x)-r['anchor'])
        for x,role,value in points:
            if x<r['start']:continue
            y=float(line(x))
            if y<=0 or abs(value/y-1)>.025:continue
            after=np.arange(x+1,min(n,x+16));before=np.arange(max(0,x-5),x)
            if len(after)<10 or not len(before):continue
            hold=c[after]>=line(after)*.965 if role=='support' else c[after]<=line(after)*1.035
            approach=c[before]>=line(before)*.965 if role=='support' else c[before]<=line(before)*1.035
            if hold.mean()<.8 or approach.mean()<.8:continue
            if visits:
                if x-visits[-1][0]<15:continue
                gap=np.arange(visits[-1][0]+1,x);bound=line(gap)
                if not len(gap) or np.max(abs(c[gap]-bound)/np.maximum(bound,1))<.05:continue
            visits.append((x,role));errors.append(abs(value/y-1))
        roles=[role for x,role in visits]
        if len(visits)<3 or len(set(roles))<2:continue
        span=visits[-1][0]-visits[0][0]
        transitions=sum(a!=b for a,b in zip(roles,roles[1:]))
        if r['span']<max(60,span*.5):continue
        active=visits[-1][0]>=n-90 and abs(r['current']/c[-1]-1)<=.10
        if not active and (len(visits)<8 or transitions<3 or span<1000):continue
        major_visits=[(x,role) for x,role in visits if (x,role) in major]
        if not active and (len(major_visits)<4 or len({role for x,role in major_visits})<2):continue
        # Both real construction anchors must themselves be observed reactions.
        if not all(any(x==a for x,role in visits) for a in r['points']):continue
        role=roles[-1];tail=np.arange(n-5,n)
        held=c[tail]>=line(tail)*.965 if role=='support' else c[tail]<=line(tail)*1.035
        q=dict(r,source='reacting-internal-rail',structure_class='internal-role-changing',
               evidence_scope='active' if active else 'historical',scale='long' if r['span']>=500 else 'medium',
               role=role,kind=role,original_role=roles[0],draw_end=n-1 if active else visits[-1][0]+15,
               known=max(r['known'],visits[-1][0]+15),contacts=len(visits),
               reactions=len(visits)-2,provisional=False,broken=bool(held.mean()<.8),
               touch_indices=[x for x,role in visits],touch_roles=roles,
               validation_indices=[x for x,role in visits if x not in r['points']],
               selection_evidence='native-mixed-role-reactions',
               reason=['고점·저점의 독립 반응으로 확인한 역할 전환 내부선'])
        q['evidence_score']=len(visits)+np.log1p(span)/3-20*float(np.mean(errors))
        output.append(q)
    return sorted(output,key=lambda r:r['evidence_score'],reverse=True)


def select_structures(df, selected, pool, pivots):
    n=len(df);c,h,l=(df[k].to_numpy(float) for k in ('Close','High','Low'))
    def price(r,x):return r['price']+r['slope']*(np.asarray(x)-r['anchor'])
    def events(r, role=None, window=15, tolerance=.035):
        role=role or r['role'];v=l if role=='support' else h;out=[]
        for x,p in pivots[window,role]:
            if x<r['start']:continue
            y=float(price(r,x))
            if y<=0 or abs(v[x]/y-1)>tolerance:continue
            after=np.arange(x+1,min(n,x+16));boundary=price(r,after)
            held=c[after]>=boundary*.965 if role=='support' else c[after]<=boundary*1.035
            if len(after)<5 or held.mean()<.8:continue
            if out and x-out[-1]<15:continue
            out.append(x)
        return out
    def duplicate(r,q):
        x=np.array([max(r['start'],q['start']),min(r.get('draw_end',n-1),q.get('draw_end',n-1))])
        if x[1]<=x[0]:return False
        a,b=price(r,x),price(q,x)
        return min(a.min(),b.min())>0 and np.max(abs(a-b)/np.minimum(a,b))<=.035

    kept=[];removed=[]
    for r in selected:
        redundant=False
        if r['source']=='confirmed-scale-extrema' and r['scale']=='short' and r['role']=='support' and r['slope']>0:
            tail=np.arange(max(r['end'],n-10),n)
            broken=(c[tail]<price(r,tail)*.965).mean()>=.8
            # Independent later retests preserve a short rail even if a parent exists.
            later=[x for x in events(r) if x>r['known']]
            for parent in selected:
                if parent['source']!='confirmed-impulse-pullback' or parent['role']!=r['role']:continue
                if parent['start']>r['start'] or parent['end']<r['end']:continue
                x=np.array(r['points']);a,b=price(r,x),price(parent,x)
                if not any(x>parent['known'] for x in later) and np.max(abs(a-b)/np.minimum(a,b))<=.05:redundant=True
            redundant=redundant or (broken and not later)
        if redundant:
            removed.append(r)
            kept.append(dict(r,structure_class='superseded-phase',
                             draw_end=min(n-1,r['known']),
                             selection_evidence='historical-phase-not-current-support'))
        else:kept.append(r)

    # Historical macro boundaries compete for independent native reactions,
    # without requiring the same role to hold today.
    covered=set()
    for r in kept:covered.update((r['role'],x//15) for x in events(r))
    historical=[]
    for r in pool:
        if r['source']!='historical-extrema':continue
        if r['span']<500 or r.get('window',0)<120:continue
        visits=events(r,window=60,tolerance=.05)
        if len(visits)<3:continue
        separated=[visits[0]]
        for x in visits[1:]:
            if x-separated[-1]>=max(60,r['span']*.15):separated.append(x)
        visits=separated
        if len(visits)<3:continue
        q=dict(r,structure_class='historical-boundary',touch_indices=visits,
               selection_evidence='multi-cycle-native-reactions',contacts=len(visits))
        historical.append(q)
    historical.sort(key=lambda r:(r['span'],r['contacts']),reverse=True)
    added=[]
    for r in historical:
        evidence={(r['role'],x//15) for x in r['touch_indices']}
        if len(evidence-covered)<2 or any(duplicate(r,q) for q in kept):continue
        kept.append(r);added.append(r);covered.update(evidence)

    # A past descending boundary with nonpositive current projection belongs
    # only to its independently verified historical interval.
    expired=[r for r in pool if r['source']=='historical-extrema' and r['current']<=0 and r.get('window',0)>=60]
    expired.sort(key=lambda r:r['span'],reverse=True)
    expired_covered=set()
    for r in expired:
        visits=[x for x in events(r,window=60) if x<=r['end']]
        evidence={(r['role'],x//15) for x in visits}
        if len(visits)<3 or len(evidence-expired_covered)<2:continue
        q=dict(r,structure_class='historical-boundary',draw_end=r['end'],
               touch_indices=visits,contacts=len(visits),selection_evidence='bounded-historical-reactions')
        if any(duplicate(q,s) for s in kept):continue
        kept.append(q);added.append(q);expired_covered.update(evidence)
    internal=internal_rails(df,pool,pivots)
    covered_internal=set()
    for r in internal:
        evidence={(r['evidence_scope'],r['scale'],role,x//15) for role,x in zip(r['touch_roles'],r['touch_indices'])}
        if len(evidence-covered_internal)<3 or any(duplicate(r,q) for q in kept):continue
        kept.append(r);added.append(r);covered_internal.update(evidence)
    return kept,added,removed
