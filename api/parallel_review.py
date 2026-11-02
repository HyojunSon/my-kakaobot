"""Test both directions of parallel copying against opposite-side price action."""
import numpy as np


def review_parallel(parent, df):
    n=len(df);w=5
    c,h,l=(df[k].to_numpy(float) for k in ('Close','High','Low'))
    role='resistance' if parent['role']=='support' else 'support'
    v=h if role=='resistance' else l
    def main(x):return parent['price']+parent['slope']*(np.asarray(x)-parent['anchor'])
    points=[]
    for x in range(max(w,parent['start']),n-w):
        if str(df.index[x].date()) in df.attrs.get('nontrading_dates',set()):continue
        extreme=v[x-w:x+w+1].max() if role=='resistance' else v[x-w:x+w+1].min()
        if v[x]!=extreme:continue
        if points and x-points[-1]<w:continue
        points.append(x)
    candidates=[]
    for anchor in points:
        if anchor>parent['end']:continue
        shift=float(v[anchor]-main(anchor))
        if (role=='support' and shift>=0) or (role=='resistance' and shift<=0):continue
        def boundary(x):return main(x)+shift
        touches=[x for x in points if x>=anchor and boundary(x)>0 and abs(v[x]/boundary(x)-1)<=.035]
        # A copied boundary may begin at one opposite pivot. Its usefulness
        # then needs a separately observed bounce/rejection, not self-contact.
        validated=[]
        for x in touches:
            future=np.arange(x+1,min(n,x+11))
            if len(future)<5:continue
            side=c[future]>=boundary(future)*.965 if role=='support' else c[future]<=boundary(future)*1.035
            move=(c[future]/c[x]-1)*(1 if role=='support' else -1)
            if np.mean(side)>=.8 and np.max(move)>=.05:validated.append(x)
        if not validated:continue
        xs=np.arange(parent['start'],parent['end']+1)
        low=np.minimum(main(xs),boundary(xs));high=np.maximum(main(xs),boundary(xs))
        if np.min(low)<=0:continue
        if not .05<=abs(shift)/np.median(c[xs])<=.8:continue
        hold=np.mean((c[xs]>=low*.965)&(c[xs]<=high*1.035))
        if hold<.85 or boundary(n-1)<=0:continue
        a=touches[0];b=touches[-1] if len(touches)>1 else min(n-1,a+10)
        recent=np.arange(max(b,n-10),n)
        broken=bool(np.mean(c[recent]<boundary(recent)*.965 if role=='support' else c[recent]>boundary(recent)*1.035)>=.8)
        # Retain a copied boundary for current use only if its opposite-side
        # reaction is recent and its proposed role has not already failed.
        if validated[-1]<n-30 or broken:continue
        q={**parent,'start':a,'end':b,'anchor':a,'price':float(boundary(a)),
           'start_price':float(boundary(a)),'current':float(boundary(n-1)),
           'points':[a,b],'touch_indices':touches,'validation_indices':validated,
           'anchor_known':[a+w,max(parent['known'],min(n-1,validated[-1]+10))],
           'known':max(parent['known'],min(n-1,validated[-1]+10)),'role':role,'kind':role,
           'span':b-a,'contacts':len(touches),'reactions':len(validated),
           'provisional':len(touches)<2,'broken':broken,'source':'reviewed-parallel-copy',
           'parent_slope':parent['slope'],'window':w,
           'selection_evidence':'opposite-pivot-and-following-reaction',
           'reason':['반대편 고점·저점에 평행 복사 후 가격 반응 확인',
                     f'접촉 {len(touches)}개 · 후속 반응 {len(validated)}개']}
        candidates.append((len(validated)*2+len(touches)+validated[-1]/n,q))
    return max(candidates,key=lambda p:p[0])[1] if candidates else None
