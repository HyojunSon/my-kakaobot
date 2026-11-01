"""Retrospective, multi-scale drawing study; never a trading backtest.

Confirmed local extrema define scale before lines are selected. Window sizes
are configurable engineering conventions, not universal trend definitions.
No manual drawing files or instrument-specific anchors are read.
"""
import numpy as np

# Vendored from my_hts/core/hierarchy_proposals.py (hierarchy-study-v2).
# Keep the desktop algorithm GUI-independent; server drawings are ephemeral.
AUTO_WARNING = '자동으로 그어진 추세선이므로 정확하지 않을 수 있습니다. 참고만 해주세요.'


def automatic_drawings(df):
    values = df[['Open','High','Low','Close']].to_numpy(float)
    bad = (~np.isfinite(values) | (values <= 0)).any(axis=1)
    bad |= df.High.to_numpy() < df[['Open','Close','Low']].max(axis=1).to_numpy()
    bad |= df.Low.to_numpy() > df[['Open','Close','High']].min(axis=1).to_numpy()
    offset = int(np.flatnonzero(bad)[-1])+1 if bad.any() else 0
    cutoff = df.attrs.get('last_invalid_date')
    if cutoff is not None:
        offset = max(offset, int(df.index.searchsorted(cutoff, side='right')))
    clean = df.iloc[offset:]
    if len(clean) < 100:
        return []
    return [dict(type='trendline', id=f"auto_{r['proposal_id']}",
                 start_date=str(clean.index[r['start']].date()), start_price=r['start_price'],
                 end_date=str(clean.index[r['end']].date()),
                 end_price=r['price']+r['slope']*(r['end']-r['anchor']),
                 color='#0891B2' if r['role']=='support' else '#9333EA',
                 automatic=True, scale=r['scale']) for r in build_hierarchy(clean)]


def build_hierarchy(df, focus=None, settings=None, diagnostics=None):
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
                if prices[x] != extreme:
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
