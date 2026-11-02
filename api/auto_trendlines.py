"""Retrospective, multi-scale drawing study; never a trading backtest.

Confirmed local extrema define scale before lines are selected. Window sizes
are configurable engineering conventions, not universal trend definitions.
No manual drawing files or instrument-specific anchors are read.
"""
import numpy as np

# Vendored from my_hts/core/hierarchy_proposals.py (hierarchy-study-v3).
# Keep the desktop algorithm GUI-independent; server drawings are ephemeral.
AUTO_WARNING = '자동으로 그어진 추세선이므로 정확하지 않을 수 있습니다. 참고만 해주세요.'


def automatic_drawings(df):
    from api.candle_quality import working_candles
    work,bad,neutral=working_candles(df)
    offset = int(np.flatnonzero(bad)[-1])+1 if bad.any() else 0
    cutoff = df.attrs.get('last_invalid_date')
    if cutoff is not None:
        offset = max(offset, int(df.index.searchsorted(cutoff, side='right')))
    clean = work.iloc[offset:]
    if len(clean) < 100:
        return []
    return [dict(type='trendline', id=f"auto_{r['proposal_id']}",
                 start_date=str(clean.index[r['start']].date()), start_price=r['start_price'],
                 end_date=str(clean.index[r['end']].date()),
                 end_price=r['price']+r['slope']*(r['end']-r['anchor']),
                 color='#0891B2' if r['role']=='support' else '#9333EA',
                 automatic=True, scale=r['scale'], source=r['source'],
                 provisional=r['provisional'], broken=r['broken']) for r in build_hierarchy(clean)
             if r['current']>0 and r.get('draw_end',len(clean)-1)>=len(clean)-1]


def _base_hierarchy(df, focus=None, settings=None, diagnostics=None):
    n = len(df)
    close = df.Close.to_numpy(float)
    low = df.Low.to_numpy(float)
    high = df.High.to_numpy(float)
    selected, evidence = [], []
    # Confirmation on both sides avoids treating the unfinished last candle
    # as an established turning point. Historical drawings remain retrospective.
    for scale, window in [('long', 120), ('medium', 45), ('short', 15)]:
        for role, prices in [('support', low), ('resistance', high)]:
            points = []
            for x in range(window, n-window):
                segment = prices[x-window:x+window+1]
                extreme = segment.min() if role == 'support' else segment.max()
                if str(df.index[x].date()) in df.attrs.get('nontrading_dates',set()) or abs(prices[x]/extreme-1) > .005:
                    continue
                # Collapse plateaus into a single extremum.
                if points and x-points[-1] < window:
                    previous = points[-1]
                    if (prices[x] <= prices[previous] if role == 'support' else prices[x] >= prices[previous]):
                        points[-1] = x
                    continue
                points.append(x)
            evidence.append(dict(scale=scale, role=role, window=window, points=points))
            pairs = list(zip(points, points[1:]))[-1:]
            if scale == 'short' and len(points) >= 3:
                # Keep the current edge AND earlier phases in the latest
                # directional swing sequence. Rising lows may accelerate;
                # falling highs may flatten without erasing the parent trend.
                run = [points[-1]]
                for x in reversed(points[:-1]):
                    follows = prices[x] < prices[run[0]] if role == 'support' else prices[x] > prices[run[0]]
                    if not follows or n-1-x > 500 or len(run) >= 5:
                        break
                    run.insert(0, x)
                adjacent = list(zip(run, run[1:]))
                pairs += list(reversed(adjacent[:-1]))
                if len(run) >= 3:
                    pairs.append((run[0], run[-1]))
            for a, b in dict.fromkeys(pairs):
                if b-a < window:
                    continue
                slope = float((prices[b]-prices[a])/(b-a))
                xs = np.arange(a, b+1)
                line = prices[a]+slope*(xs-a)
                wrong = close[xs] < line*.965 if role == 'support' else close[xs] > line*1.035
                if wrong.mean() > .15:
                    continue
                # A boundary floating far away from almost all intervening
                # candles is a chord between unrelated phases, not a box edge.
                deviation = np.median(abs(prices[xs]-line)/line)
                stretched = (role == 'resistance' and prices[b]/prices[a] > 2) or (role == 'support' and prices[b]/prices[a] < .5)
                if stretched and deviation > .15:
                    continue
                current = float(prices[a]+slope*(n-1-a))
                if current <= 0:
                    continue
                recent = np.arange(max(b, n-10), n)
                boundary = prices[a]+slope*(recent-a)
                broken = bool(np.mean(close[recent] < boundary*.965 if role == 'support' else close[recent] > boundary*1.035) >= .8)
                label = dict(long='장기', medium='중기', short='단기')[scale]
                state = '현재는 이탈한 과거 기준선' if broken else '현재 반응을 확인할 기준선'
                r = dict(start=a, end=b, anchor=a, price=float(prices[a]), start_price=float(prices[a]),
                         slope=slope, current=current, points=[a,b], touch_indices=[a,b],
                         anchor_known=[a+window,b+window], known=b+window, draw_end=n-1,
                         role=role, kind=role, scale=scale, span=b-a, score=float(window),
                         contacts=2, reactions=0, pair_id=None, provisional=True, broken=broken,
                         reason=[f'{label} 변곡점 연결', state, '두 기준점으로 만든 후보이며 추가 반응 확인 필요'],
                         rules='hierarchy-study-v2', source='confirmed-scale-extrema')
                # Cross-scale duplicates add no information to the chart.
                duplicate = any(max(abs((q['price']+q['slope']*(t-q['anchor']))-(r['price']+slope*(t-a)))/max(close[t],1) for t in (max(a,q['start']),n-1)) < .015 for q in selected)
                if not duplicate:
                    selected.append(r)
    selected = selected[:getattr(settings, 'max_lines', 10)]
    for i, row in enumerate(selected):
        row['proposal_id'] = i+1
    if diagnostics is not None:
        diagnostics.update(qualified=selected, hierarchy=evidence, focus=focus or (0,n-1),
                           method='hierarchy-study-v2')
    return selected


def build_hierarchy(df, focus=None, settings=None, diagnostics=None):
    """Preserve current structural rails and add validated historical channels.

    Anchors never move to improve a fit. Parallel copies retain exactly the
    parent's slope and need two independently confirmed opposite-side pivots.
    This is retrospective drawing, not a causal trading signal generator.
    """
    base = _base_hierarchy(df, focus)
    n=len(df)
    c,h,l=(df[k].to_numpy(float) for k in ('Close','High','Low'))
    pool=[];historical_pool=[];pivots={}
    for w in (15,30,60,120):
        for role,prices in (('support',l),('resistance',h)):
            points=[]
            for x in range(w,n-w):
                part=prices[x-w:x+w+1]
                extreme=part.min() if role=='support' else part.max()
                if str(df.index[x].date()) in df.attrs.get('nontrading_dates',set()) or abs(prices[x]/extreme-1)>.005:continue
                # Require an actual excursion on both sides of the extremum.
                if role=='support':prominence=min(h[x-w:x+1].max(),h[x:x+w+1].max())/prices[x]-1
                else:prominence=prices[x]/max(l[x-w:x+1].min(),l[x:x+w+1].min())-1
                if prominence<.04:continue
                if points and x-points[-1][0]<w:
                    if (prices[x]<=prices[points[-1][0]] if role=='support' else prices[x]>=prices[points[-1][0]]):points[-1]=(x,float(prominence))
                else:points.append((x,float(prominence)))
            pivots[w,role]=points

    def price(r,x):return r['price']+r['slope']*(np.asarray(x)-r['anchor'])
    def same(a,b):
        # Distinct slopes must not be collapsed just because they cross today.
        xs=np.array([max(a['start'],b['start']),n-1])
        ya,yb=price(a,xs),price(b,xs)
        return np.max(abs(ya-yb)/np.maximum(c[xs],1))<.015

    for w in (120,60,30,15):
        scale='long' if w>=60 else 'medium' if w==30 else 'short'
        for role,prices in (('support',l),('resistance',h)):
            pts=pivots[w,role]
            for j,(b,pb) in enumerate(pts):
                # Broader scales retain older origins. Smaller scales cannot
                # jump arbitrarily across dozens of unrelated local waves.
                older=pts[:j] if w>=60 else pts[max(0,j-3):j]
                for a,pa in older:
                    if b-a<w:continue
                    slope=float((prices[b]-prices[a])/(b-a))
                    xs=np.arange(a,b+1);line=prices[a]+slope*(xs-a)
                    if np.min(line)<=0:continue
                    wrong=c[xs]<line*.965 if role=='support' else c[xs]>line*1.035
                    if wrong.mean()>.15:continue
                    wick_wrong=prices[xs]<line*.965 if role=='support' else prices[xs]>line*1.035
                    if wick_wrong.mean()>.25:continue
                    run=longest=0
                    for v in wrong:
                        run=run+1 if v else 0;longest=max(longest,run)
                    if longest>max(5,w//2):continue
                    current=float(prices[a]+slope*(n-1-a))
                    touches=[x for x,p in pts if a<=x and abs(prices[x]-(prices[a]+slope*(x-a)))<=prices[x]*.035]
                    later=[x for x in touches if x>b]
                    score=2*min(len(touches),5)+np.log1p(b-a)+min(pa+pb,1)*2
                    score+=min(len(later),3)+b/max(n-1,1)
                    # Historical rails survive, but irrelevant remote rails
                    # should not crowd out current structure.
                    score-=min(abs(current/c[-1]-1),2)*2
                    recent=np.arange(max(b,n-10),n);bound=prices[a]+slope*(recent-a)
                    broken=bool(np.mean(c[recent]<bound*.965 if role=='support' else c[recent]>bound*1.035)>=.8)
                    r=dict(start=a,end=b,anchor=a,price=float(prices[a]),start_price=float(prices[a]),
                           slope=slope,current=current,points=[a,b],touch_indices=touches,
                           anchor_known=[a+w,b+w],known=b+w,draw_end=n-1,role=role,kind=role,
                           scale=scale,span=b-a,score=float(score),contacts=len(touches),reactions=len(later),
                           pair_id=None,provisional=len(later)==0,broken=broken,window=w,
                           reason=[],rules='hierarchy-study-v3',source='historical-extrema')
                    # Human-readable descriptions are not part of scoring.
                    r['reason']=['확인된 고점·저점 연결',f'독립 접점 {len(touches)}개',
                                 '현재 이탈한 과거 기준선' if broken else '현재 반응을 살펴볼 기준선']
                    if current<=0:historical_pool.append(r)
                    else:pool.append(r)
    # Parallel channels: opposite pivots set the offset; a separate opposite
    # pivot must confirm it. Never use the current quote to move the rail.
    copies=[]
    for r in pool:
        w=r['window'];opposite='resistance' if r['role']=='support' else 'support'
        prices=h if opposite=='resistance' else l
        pts=[x for x,p in pivots[w,opposite] if r['start']<=x<=r['end']]
        if len(pts)<2:continue
        residual=np.array([prices[x]-price(r,x) for x in pts])
        index=int(np.argmax(residual) if opposite=='resistance' else np.argmin(residual))
        shift=float(residual[index])
        if (opposite=='resistance' and shift<=0) or (opposite=='support' and shift>=0):continue
        touches=[x for x in pts if abs(prices[x]-(price(r,x)+shift))<=prices[x]*.035]
        if len(touches)<2 or touches[-1]-touches[0]<w:continue
        xs=np.arange(r['start'],r['end']+1);main=price(r,xs);copy=main+shift
        lower=np.minimum(main,copy);upper=np.maximum(main,copy)
        if lower.min()<=0:continue
        width=abs(shift)/np.median(c[xs])
        if not .05<=width<=.8:continue
        if np.mean((c[xs]>=lower*.965)&(c[xs]<=upper*1.035))<.85:continue
        a,b=touches[0],touches[-1];value=float(price(r,a)+shift)
        recent=np.arange(max(b,n-10),n);bound=price(r,recent)+shift
        broken=bool(np.mean(c[recent]<bound*.965 if opposite=='support' else c[recent]>bound*1.035)>=.8)
        parent=(r['role'],r['start'],r['end'],w)
        q={**r,'start':a,'end':b,'anchor':a,'price':value,'start_price':value,
           'current':float(price(r,n-1)+shift),'points':[a,b],
           'touch_indices':touches,'anchor_known':[a+w,b+w],
           'known':max(r['known'],b+w),'role':opposite,'kind':opposite,
           'span':b-a,'contacts':len(touches),'reactions':0,'provisional':False,
           'score':r['score']+1,'source':'validated-parallel-copy','broken':broken,
           'parent_key':parent,'parent_slope':r['slope'],
           'reason':[]}
        q['reason']=['기준선의 기울기를 유지한 평행선',f'반대편 독립 접점 {len(touches)}개 확인']
        if q['current']>0:copies.append(q)
    pool+=copies
    # A generated candidate is not automatically an accepted trendline.
    # Keep the main phase hypotheses; additional rails need fresh evidence
    # observed after their anchors were confirmed, not the anchors themselves.
    def same_episode(a,b):
        left=max(a['start'],b['start']);right=n-1
        xs=np.array([left,right])
        ya,yb=price(a,xs),price(b,xs)
        if np.min(ya)<=0 or np.min(yb)<=0:return False
        return bool(np.max(abs(ya-yb)/np.minimum(ya,yb))<=.035)

    selected=[]
    for r in base:
        if not any(same_episode(r,q) for q in selected):selected.append(r)
    covered=set()
    for r in selected:
        covered.update((r['role'],int(x)//15) for x in r.get('touch_indices',r['points']))
    eligible=[]
    for r in pool:
        w=r['window'];prices=l if r['role']=='support' else h
        witnesses=[]
        for x,prominence in pivots[w,r['role']]:
            if x<=r['known'] or x+w>=n:continue
            y=float(price(r,x))
            if y<=0 or abs(prices[x]-y)/y>.035:continue
            # A contact is a separate visit only after a meaningful excursion.
            since=np.arange(max(r['end']+1,x-w),x)
            if not len(since) or np.max(abs(c[since]-price(r,since))/np.maximum(price(r,since),1))<.05:continue
            future=np.arange(x+1,x+w+1);boundary=price(r,future)
            holds=c[future]>=boundary*.965 if r['role']=='support' else c[future]<=boundary*1.035
            if np.mean(holds)<.8:continue
            if not witnesses or x-witnesses[-1]>=w:witnesses.append(x)
        if not witnesses:continue
        # Supplemental rails must still describe an active phase. A reaction
        # years ago cannot justify extending that line across today's candles.
        if witnesses[-1] < n-max(60,2*w):continue
        tail=np.arange(max(0,n-10),n);boundary=price(r,tail)
        active=c[tail]>=boundary*.965 if r['role']=='support' else c[tail]<=boundary*1.035
        if np.mean(active)<.8:continue
        r['validation_indices']=witnesses
        r['selection_evidence']='post-confirmation-independent-reaction'
        # Price-path comparisons use the same phase; relevance is not a
        # mandate that every historical rail must still be support today.
        r['evidence_score']=len(witnesses)+np.log1p(r['span'])/5
        eligible.append(r)
    remaining=sorted(eligible,key=lambda r:r['evidence_score'],reverse=True)
    while remaining:
        r=remaining.pop(0)
        if any(same_episode(r,q) for q in selected):continue
        evidence={(r['role'],int(x)//15) for x in r['validation_indices']}
        # Multiple candidate pairs explaining the same reaction form one
        # episode; retain its strongest representative rather than a fan.
        if not evidence-covered:continue
        if r['source']=='validated-parallel-copy':
            parent=next(q for q in pool if q['source']=='historical-extrema' and
                        (q['role'],q['start'],q['end'],q['window'])==r['parent_key'])
            # Do not force a weak parent onto the chart for a copied line.
            if not any(abs(q['slope']-parent['slope'])<1e-9 and
                       abs(float(price(q,parent['anchor']))-parent['price'])<1e-6 for q in selected):continue
        selected.append(r);covered.update(evidence)
    from api.structural_context import context_candidates
    context=context_candidates(df,pool)
    for r in context:
        existing=next((i for i,q in enumerate(selected) if same_episode(r,q)),None)
        if existing is None:selected.append(r)
        elif r['source']=='confirmed-role-reversal':
            original=selected[existing]
            # A nearby line's retest is not evidence for moving an existing
            # structural rail. Relabel only the exact same geometry.
            if abs(original['slope']-r['slope'])<1e-9 and abs(float(price(original,r['anchor']))-r['price'])<1e-6:
                selected[existing]=r
    pool+=context
    from api.structure_selection import select_structures
    selected,structural_added,structural_removed=select_structures(df,selected,pool+historical_pool,pivots)
    pool+=historical_pool
    existing_ids={id(r) for r in pool}
    pool.extend(r for r in structural_added if id(r) not in existing_ids)
    from api.parallel_review import review_parallel
    for parent in list(selected):
        if 'parallel-copy' in parent['source'] or parent.get('structure_class')=='historical-boundary':continue
        counterpart=review_parallel(parent,df)
        if counterpart is None or any(same_episode(counterpart,q) for q in selected):continue
        pair=parent.get('pair_id') or f"reviewed-{len(selected)}"
        parent['pair_id']=pair;counterpart['pair_id']=pair
        selected.append(counterpart)
    for i,r in enumerate(selected):r['proposal_id']=i+1
    if diagnostics is not None:
        diagnostics.update(qualified=pool,focus=focus or (0,n-1),method='hierarchy-structure-selection-v6',
                           selection=dict(input_candidates=len(pool)+len(base),
                                          independently_validated=len(eligible),selected=len(selected),display_limit=None,
                                          structural_added=len(structural_added),redundant_removed=len(structural_removed)))
    return selected
