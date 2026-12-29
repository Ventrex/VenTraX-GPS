"""Shrinking play field ("storm" like Fortnite). Pure functions, no Flask or database.

A phase announces the next, smaller field `warning_sec` before it takes effect, so everybody can walk to the
new centre; then the field shrinks. The new field always lies inside the current one.
"""
import math
import random

M_LAT = 111320.0
MIN_RADIUS_M = 350.0          # the last field: never smaller than this mean radius (runners must still be able to hide)
TINY_FIELD_M = 50.0           # an automatic last field is never smaller than this
FINAL_HOLD_SEC = 300          # the last field stays for at least the last 5 minutes of the game
AUTO_GAP_SEC = 300            # automatic schedule: at least this long between two shrinks ...
AUTO_LEAD_SEC = 600           # ... and announced at most this long before
SMALLEST_REST = .6            # one shrink leaves at least this part of the radius
MAX_CORNERS = 700             # of the field with its red areas; more would take too long to work out
NEAR_M = 150                  # further outside the field than this: not taking part, the zone does not wait for you


def _kx(lat):
    return M_LAT * math.cos(math.radians(lat))


def centroid(points):
    return (sum(p['lat'] for p in points) / len(points), sum(p['lng'] for p in points) / len(points))


def mean_radius_m(points):
    c = centroid(points)
    kx = _kx(c[0])
    return sum(math.hypot((p['lat'] - c[0]) * M_LAT, (p['lng'] - c[1]) * kx) for p in points) / len(points)


def smallest_radius(start_m, wanted_m):
    """Mean radius of the last field; wanted_m 0 = automatic: half the field you started with (350 m at most).
    A field hardly bigger than wanted_m would never shrink (a quick field of 300 m, minimum 350 m): automatic too."""
    if wanted_m and start_m >= wanted_m * 1.15:
        return float(wanted_m)
    return min(MIN_RADIUS_M, max(TINY_FIELD_M, start_m / 2))


def outside_m(p, points):
    """How far a player is outside the field (0 = inside)."""
    return 0.0 if point_in_polygon(p['lat'], p['lng'], points) else _edge_distance_m(p['lat'], p['lng'], points)


def _moved(players, metres, rng):
    """All players the same bit aside. With two players the exact middle would tell where the other one is."""
    if not players or not metres:
        return players
    angle, d = rng.uniform(0, 2 * math.pi), rng.uniform(.4, 1) * metres
    north, east = math.sin(angle) * d / M_LAT, math.cos(angle) * d / _kx(players[0]['lat'])
    return [{'lat': p['lat'] + north, 'lng': p['lng'] + east} for p in players]


def point_in_polygon(lat, lng, points):
    inside = False
    j = len(points) - 1
    for i in range(len(points)):
        yi, xi = points[i]['lat'], points[i]['lng']
        yj, xj = points[j]['lat'], points[j]['lng']
        if (xi > lng) != (xj > lng):
            if lat < (yj - yi) * (lng - xi) / ((xj - xi) or 1e-12) + yi:
                inside = not inside
        j = i
    return inside


def _scaled(points, center, factor):
    clat, clng = center
    return [{'lat': round(clat + (p['lat'] - clat) * factor, 7), 'lng': round(clng + (p['lng'] - clng) * factor, 7)}
            for p in points]


def shrink_polygon(points, factor=0.7, rng=None, forbidden=None, players=None):
    """Retain the requested fraction of *playable* area, including irregular fields.

    Work in local metres rather than lat/lon degrees. Never replace a concave field
    with a tiny inscribed circle. First try the familiar moved/scaled outline, then
    try an inward buffer or a one-sided trim. Keep forbidden strips/circles fixed.
    If no safe contiguous outline meets the area target, keep the current field.
    """
    from shapely.geometry import Polygon, Point, LineString, box
    from shapely.ops import unary_union, nearest_points
    from shapely.affinity import scale, rotate, translate
    rng = rng or random.Random()
    c0 = centroid(points)
    kx = max(1e-6, _kx(c0[0]))
    def xy(p):
        return ((p['lng'] - c0[1]) * kx, (p['lat'] - c0[0]) * M_LAT)
    def ll(pt):
        return {'lat': round(c0[0] + pt[1] / M_LAT, 7), 'lng': round(c0[1] + pt[0] / kx, 7)}
    old = Polygon([xy(p) for p in points])
    if not old.is_valid or old.area < 1:
        return points, {'lat': c0[0], 'lng': c0[1]}
    obstacles = []
    for f in forbidden or []:
        try:
            if f['type'] == 'circle':
                obstacles.append(Point(xy(f)).buffer(float(f['radius']), quad_segs=32))
            elif f['type'] == 'line':
                obstacles.append(LineString([xy(p) for p in f['points']]).buffer(float(f['width']) / 2))
        except (ValueError, KeyError, TypeError):
            continue
    blocked = unary_union(obstacles)
    playable = old.difference(blocked)
    if playable.area < 1:
        c = old.representative_point()
        return points, ll(c.coords[0])
    target = playable.area * factor ** 2
    # Stay a little inside the edge to account for rounding in the wire format.
    inner = old.buffer(-0.15)
    if inner.is_empty:
        return points, ll(playable.representative_point().coords[0])
    # Freeze the equal-weight player mean at announcement time. Keep a
    # clearance for rounding, buffered curves and differences in map scale.
    spots = [xy(p) for p in players or [] if all(isinstance(p.get(k), (int, float))
             and math.isfinite(p[k]) for k in ('lat', 'lng'))]
    aim = None
    if spots:
        avg = Point(sum(x for x, _ in spots)/len(spots), sum(y for _, y in spots)/len(spots))
        allowed = playable.buffer(-3)
        if allowed.is_empty:
            return points, ll(playable.representative_point().coords[0])
        aim = nearest_points(avg, allowed)[1]
    best = None
    def consider(poly):
        nonlocal best
        if poly.geom_type != 'Polygon' or not poly.is_valid or poly.is_empty or poly.interiors:
            return False
        if not inner.covers(poly):
            return False
        safe = poly.difference(blocked)
        ratio = safe.area / playable.area
        if ratio < factor ** 2 - .015 or ratio > .995 or safe.is_empty:
            return False
        score = abs(safe.area - target) / playable.area
        if score > .03:
            return False
        rank = (score,)
        if aim is not None:
            # Favour a zone around the group, including for concave outlines.
            rank = (not poly.covers(aim), max(0, score-.006), poly.centroid.distance(aim), score)
        if best is None or rank < best[3]:
            best = (score, poly, safe, rank)
        return score <= .006
    # Preserve the shape and move the centre in ordinary convex playfields.
    radius = mean_radius_m(points)
    if aim is not None:
        # Translate the actual outline, not only the marker. When players are
        # near an edge, move only as far as containment permits.
        origin = old.centroid
        def placed(f):
            shape = scale(old, xfact=f, yfact=f, origin=origin)
            dx, dy = aim.x-origin.x, aim.y-origin.y
            def move(t):
                return translate(shape, xoff=dx*t, yoff=dy*t)
            full = move(1)
            if inner.covers(full) or not inner.covers(shape):
                return full
            lo, hi = 0., 1.
            for _ in range(14):
                mid = (lo+hi)/2
                if inner.covers(move(mid)): lo = mid
                else: hi = mid
            return move(lo)
        if not consider(placed(factor)):
            lo, hi = 0., 1.
            for _ in range(15):
                f = (lo+hi)/2
                candidate = placed(f)
                consider(candidate)
                if candidate.difference(blocked).area < target: lo = f
                else: hi = f
    else:
        for off_factor in (.25, .12, 0):
            for _ in range(8 if off_factor else 1):
                angle = rng.uniform(0, 2 * math.pi)
                off = rng.uniform(0, off_factor * radius)
                origin = (math.cos(angle)*off, math.sin(angle)*off)
                candidate = scale(old, xfact=factor, yfact=factor, origin=origin)
                if consider(candidate):
                    break
            if best and best[0] <= .006:
                break
    def tune(builder, lo, hi):
        # builder retains more geometry as parameter grows.
        for _ in range(24):
            mid = (lo + hi) / 2
            poly = builder(mid)
            area = poly.difference(blocked).area
            consider(poly)
            if area < target: lo = mid
            else: hi = mid
    if not best or best[0] > .006:
        span = max(old.bounds[2]-old.bounds[0], old.bounds[3]-old.bounds[1])
        # Inward offset becomes larger as x grows from -span to zero.
        tune(lambda x: inner.buffer(x, join_style=2), -span, 0)
        # One-sided trimming preserves a large connected part of L-shaped fields.
        for ang in (0, 45, 90, 135, 180, 225, 270, 315):
            turned = rotate(inner, ang, origin=(0, 0))
            x0,y0,x1,y1 = turned.bounds
            def clipped(x):
                poly = rotate(turned.intersection(box(x0-1, y0-1, x, y1+1)), -ang, origin=(0,0))
                # Numerically enforce containment.
                return poly.intersection(inner)
            tune(clipped, x0, x1)
            if best and best[0] <= .006: break
    if best is None or best[0] > .03:
        c = playable.representative_point()
        return points, ll(c.coords[0])
    _, poly, safe, _ = best
    # An excluded railway may split the zone. Announce a point in the largest safe part, not on the tracks.
    if safe.geom_type == 'MultiPolygon':
        safe = max(safe.geoms, key=lambda g: g.area)
    c = safe.representative_point()
    if aim is not None:
        inset = poly.buffer(-0.2).intersection(allowed)
        if inset.is_empty:
            return points, ll(aim.coords[0])
        c = nearest_points(aim, inset)[1]
    result = [ll(p) for p in list(poly.exterior.coords)[:-1]]
    # Rounding and slivers are never allowed to push the new boundary outside the old one.
    if len(result) < 3 or not old.covers(Polygon([xy(p) for p in result])):
        return points, ll(c.coords[0])
    return result, ll(c.coords[0])


def _edge_distance_m(lat, lng, points):
    kx = _kx(lat)
    px, py = lng * kx, lat * M_LAT
    best = float('inf')
    for i in range(len(points)):
        a, b = points[i], points[(i + 1) % len(points)]
        ax, ay, bx, by = a['lng'] * kx, a['lat'] * M_LAT, b['lng'] * kx, b['lat'] * M_LAT
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def _circle_inside(points, factor):
    """Awkward (L-shaped...) fields: the new field becomes a circle around the roomiest spot, so it always fits."""
    lats, lngs = [p['lat'] for p in points], [p['lng'] for p in points]
    best, best_d = None, -1.0
    for i in range(16):
        for j in range(16):
            lat = min(lats) + (max(lats) - min(lats)) * (i + .5) / 16
            lng = min(lngs) + (max(lngs) - min(lngs)) * (j + .5) / 16
            if point_in_polygon(lat, lng, points):
                d = _edge_distance_m(lat, lng, points)
                if d > best_d:
                    best, best_d = (lat, lng), d
    if best is None:
        best, best_d = centroid(points), 10.0
    radius = max(10.0, min(best_d * 0.95, mean_radius_m(points) * factor))
    return regular_polygon(best[0], best[1], radius, 20), {'lat': round(best[0], 7), 'lng': round(best[1], 7)}


def _walk_m(component, start, goal):
    """Shortest way from start to goal inside one polygon: along its corners (visibility graph), never straight
    across a red area. With too many corners to work out: an amount that is always enough."""
    import heapq
    import numpy as np
    import shapely
    direct = shapely.LineString([start, goal])
    if component.covers(direct):
        return start.distance(goal)
    rings = [component.exterior, *component.interiors]
    corners = np.array([start.coords[0], goal.coords[0], *(c for ring in rings for c in ring.coords[:-1])])
    if len(corners) <= MAX_CORNERS:
        shapely.prepare(component)
        best = np.full(len(corners), np.inf)
        best[0], queue = 0.0, [(0.0, 0)]
        while queue:
            walked, i = heapq.heappop(queue)
            if walked > best[i]:
                continue
            if i == 1:
                return walked
            total = walked + np.hypot(*(corners - corners[i]).T)
            closer = np.flatnonzero(total < best)
            lines = shapely.linestrings(np.stack([np.broadcast_to(corners[i], (len(closer), 2)), corners[closer]], axis=1))
            free = shapely.covers(component, lines) | (total[closer] - walked < 1e-9)
            for j in closer[free]:
                best[j] = total[j]
                heapq.heappush(queue, (float(total[j]), int(j)))
    # Straight on, and at most half way round everything that is in between.
    return start.distance(goal) + sum(ring.length / 2 for ring in rings if ring.intersects(direct))


def travel_seconds(points, target, forbidden, players, walk_kmh=4, safety_sec=60):
    """Estimate a safe route inside the current playable geometry, in local metres.
    Never assume a railway can be crossed. None means no known safe route.
    A detour allowance accounts for paths not represented in the polygons.
    Who is outside the field (or in a red area) first walks back to the nearest safe spot.
    """
    from shapely.geometry import Polygon, Point, LineString
    from shapely.ops import unary_union, nearest_points
    lat, lng = centroid(points)
    kx = max(1e-6, _kx(lat))
    def xy(p):
        return ((p['lng']-lng)*kx, (p['lat']-lat)*M_LAT)
    old = Polygon([xy(p) for p in points])
    new = Polygon([xy(p) for p in target])
    obstacles = []
    for f in forbidden or []:
        if f['type'] == 'circle':                     # 16 corners just outside the circle: quick to work out
            obstacles.append(Point(xy(f)).buffer((float(f['radius'])+2)/math.cos(math.pi/16), quad_segs=4))
        elif f['type'] == 'line':
            obstacles.append(LineString([xy(p) for p in f['points']]).buffer(float(f['width'])/2+2, quad_segs=2))
    safe = old.difference(unary_union(obstacles))
    components = [g for g in getattr(safe, 'geoms', [safe]) if g.geom_type == 'Polygon' and not g.is_empty]
    if not components:
        return None
    longest = 0
    for player in players:
        start = Point(xy(player))
        component = min(components, key=start.distance)
        back = start.distance(component)
        if back:                                          # a metre inside: exactly on the edge counts as outside
            inset = component.buffer(-1)
            start = nearest_points(start, component if inset.is_empty else inset)[1]
        goal_area = component.intersection(new.buffer(-2))
        if goal_area.is_empty:
            return None
        if goal_area.covers(start):
            longest = max(longest, back)
            continue
        length = _walk_m(component, start, nearest_points(start, goal_area)[1])
        longest = max(longest, back + length)
    return math.ceil(longest * 1.35 / (walk_kmh / 3.6) + safety_sec)


def next_shrink(state, cfg, radius_m, min_r):
    """-> (when the next shrink is due, how long before that everybody hears it, mean radius after it). Times in seconds
    of play time. The one place that decides this: the game, the phones and the plan in the form all use it.
    interval_sec 0 = automatic: what is left to shrink is spread over what is left of the game. So a shrink that came late
    (somebody had to walk far) is made up for, and the steps are bigger when there is no time for all of them."""
    phase, last, gap = state.get('phase', 0), state.get('last_shrink_at'), cfg['interval_sec']
    due, lead, factor = cfg['headstart_sec'] + cfg['first_sec'], cfg.get('warning_sec', 0), cfg['factor']
    radius_m = max(radius_m, min_r)
    if cfg.get('step_m'):                                                # equal steps, not (much) more than step_m
        steps = max(math.ceil((radius_m - min_r) / cfg['step_m'] - .1), math.ceil(math.log(min_r / radius_m) / math.log(SMALLEST_REST)))
    else:
        steps = math.ceil(math.log(min_r * 1.05 / radius_m) / math.log(factor))
    if gap:
        if not phase:
            lead = min(lead, cfg['first_sec'] // 2)                      # not announced before the headstart ends
        elif 'transition_min_sec' in cfg and last is not None:
            due = last + gap
        else:
            due += phase * gap
    else:
        walk, length = cfg.get('transition_min_sec', 0) + 30, cfg['duration_sec']            # 30: never late by a few seconds
        shortest = max(AUTO_GAP_SEC, walk)
        end = length - max(2 * cfg.get('final_hold_sec', FINAL_HOLD_SEC), length // 10)      # some time to spare
        if phase:
            last = due if last is None else last
            steps = max(1, min(steps, (end - last + 60) // shortest))                        # 60: one that was seconds late
            gap = max(shortest, (end - last) // steps)
            due = last + gap
        else:
            steps, gap = min(steps, 1 + max(0, end - due + 60) // shortest), cfg['first_sec']
        lead = min(gap, max(walk, min(AUTO_LEAD_SEC, gap // 2)))
    radius = radius_m - (radius_m - min_r) / max(1, steps)
    if not cfg.get('step_m'):
        radius = min(radius, radius_m * factor)
    return due, lead, max(min_r, radius, radius_m * min(SMALLEST_REST, factor))


def plan(cfg, start_m):
    """What is known beforehand: [(announced at, shrinks at, radius after it)] and the radius of the last field.
    In the game a shrink comes later when somebody needs more time to walk."""
    min_r = smallest_radius(start_m, cfg.get('min_radius_m', MIN_RADIUS_M))
    state, radius_m, rows, tick = {}, start_m, [], 5                     # the game looks every 5 seconds: always a bit late
    while radius_m > min_r * 1.05 and len(rows) < 100:
        due, lead, radius = next_shrink(state, cfg, radius_m, min_r)
        at = max(due, due - lead + tick + cfg.get('transition_min_sec', 0))
        if at > cfg['duration_sec'] - cfg.get('final_hold_sec', FINAL_HOLD_SEC):
            break
        radius_m = radius
        rows.append((due - lead, at, radius_m))
        state = {'phase': len(rows), 'last_shrink_at': at + tick}
    return rows, min_r


def step(state, elapsed, cfg, points, rng=None, forbidden=None, players=None):
    """Advance the shrink schedule.
    state: {'phase': int, 'pending': None | {'phase', 'points', 'center', 'at'}}   (stored by the caller)
    cfg:   headstart_sec, first_sec, interval_sec (0 = automatic, needs duration_sec), warning_sec, factor or step_m
           (+ optional min_radius_m, duration_sec, final_hold_sec, spread: how far the new centre may lie from the
           middle of the players, as part of the radius)
    -> (state, events)   events: ('warn', info) / ('shrink', info) / ('final', info)"""
    state = dict(state or {})
    state.setdefault('phase', 0)
    state.setdefault('pending', None)
    events = []
    nxt = state['phase'] + 1
    dynamic = 'transition_min_sec' in cfg
    pending = state['pending']
    cur = mean_radius_m(points)
    if not state['phase']:
        state.setdefault('start_m', cur)
    min_r = smallest_radius(state.get('start_m') or cur, cfg.get('min_radius_m', MIN_RADIUS_M))
    t_shrink, lead, new_m = next_shrink(state, cfg, cur, min_r)
    players = [p for p in players or [] if outside_m(p, points) <= NEAR_M]
    hold = cfg.get('final_hold_sec', FINAL_HOLD_SEC)

    previous_tick = state.get('last_tick')
    if dynamic:
        state['last_tick'] = elapsed
        # A server/container outage must not silently consume the remaining warning.
        # Reannounce the exact same candidate with a fresh safe walking allowance.
        if pending and (previous_tick is None or elapsed - previous_tick > 25) and elapsed >= pending['at'] - 25:
            walking = travel_seconds(points, pending['points'], forbidden, players or [],
                                     cfg.get('walk_kmh', 4), cfg.get('safety_sec', 60))
            if walking is None:
                state['pending'] = None
                state['retry_at'] = elapsed+30
                events.append(('cancel', {'phase': pending['phase']}))
                return state, events
            deadline = max(elapsed + cfg['transition_min_sec'], elapsed + walking)
            if cfg.get('duration_sec') and deadline > cfg['duration_sec']-hold:
                state['pending'] = None
                state['final'] = True
                events.append(('final', {'phase':state['phase']}))
                return state, events
            pending = state['pending'] = {**pending,'at':deadline,'announced_at':elapsed,
                                           'revision':int(pending.get('revision',0))+1,'push_thresholds':[]}
            events.append(('warn', {'phase':pending['phase'],'points':pending['points'],'center':pending['center'],
                                    'in_sec':int(deadline-elapsed),'revision':pending['revision']}))
            return state,events
    if pending is None:
        if state.get('final'):
            return state, events
        last = cur <= min_r * 1.05 or bool(cfg.get('duration_sec')) and t_shrink > cfg['duration_sec'] - hold
        if elapsed >= max(t_shrink - lead, state.get('retry_at', 0)) or last and state['phase']:   # say so at once
            if last:
                state['final'] = True
                events.append(('final', {'phase': state['phase']}))
                return state, events
            factor = new_m / cur
            found, walking = None, None
            rng = rng or random.Random()
            for around in (_moved(players, cfg.get('spread', 0) * cur, rng), [], []):   # or else a spot all can walk to
                new_pts, center = shrink_polygon(points, factor, rng, forbidden=forbidden, players=around)
                if new_pts == points or mean_radius_m(new_pts) < min_r * .95:
                    continue
                found = (new_pts, center)
                if not dynamic:
                    break
                try:
                    walking = travel_seconds(points, new_pts, forbidden, players,
                                             cfg.get('walk_kmh', 4), cfg.get('safety_sec', 60))
                except (ValueError, KeyError, TypeError):
                    walking = None
                if walking is not None:
                    break
            if not found:
                state['final'] = True
                events.append(('final', {'phase': state['phase']}))
                return state, events
            new_pts, center = found
            if dynamic:
                if walking is None:
                    # Do not make a player cross an excluded corridor. Retry later without shrinking.
                    state['retry_at'] = elapsed + 30
                    return state, events
                t_shrink = max(t_shrink, elapsed + cfg['transition_min_sec'], elapsed + walking)
                if cfg.get('duration_sec') and t_shrink > cfg['duration_sec'] - hold:
                    state['final'] = True
                    events.append(('final', {'phase': state['phase']}))
                    return state, events
            state.pop('retry_at', None)
            pending = state['pending'] = {'phase': nxt, 'points': new_pts, 'center': center, 'at': t_shrink,
                                           'announced_at': elapsed, 'revision':0}
            events.append(('warn', {'phase': nxt, 'in_sec': max(0, int(t_shrink - elapsed)), 'points': new_pts,
                                    'center': center}))
    if pending is not None and elapsed >= pending['at']:
        state['last_shrink_at'] = elapsed
        state['last_transition'] = {'phase': pending['phase'], 'announced_at': pending.get('announced_at', pending['at']-lead),
                                    'at': elapsed, 'previous_points': points}
        state['phase'] = pending['phase']
        state['pending'] = None
        events.append(('shrink', {'phase': pending['phase'], 'points': pending['points'], 'center': pending['center']}))
    return state, events


def regular_polygon(lat, lng, radius_m, n=24):
    kx = _kx(lat)
    return [{'lat': round(lat + math.sin(2 * math.pi * i / n) * radius_m / M_LAT, 7),
             'lng': round(lng + math.cos(2 * math.pi * i / n) * radius_m / kx, 7)} for i in range(n)]
