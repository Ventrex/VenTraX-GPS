"""
VenTrax bots: map data, walking routes and a simple hunter/runner brain.

Nothing in here touches the database or Flask, so it can be tested on its own.

How it works
  1. Terrain: OpenStreetMap data of the play area is downloaded (Overpass API, configurable so you can
     point it at your own server) and drawn onto a grid of ~6 m cells:
        blocked  = water, buildings, railways, motorways, outside the play field
        brush    = woods, scrub, heath, wetland  (walkable, but at half speed)
        normal   = everything else
        paths    = footpaths, roads and bridges are always walkable, even over water/rails/brush
  2. Routes: A* over that grid (8 directions, no cutting corners).
  3. Brain: runners flee to a spot far from the hunters, hunters chase the nearest runner.

Known limits: OSM may omit private property, smaller fences and temporary obstacles. Live games
only use mapped public routes/open areas; the 6 m grid approximates distances, and bots know where everyone is.
They never use offline/pause. Missing map data must not be used for blind movement in live games.
"""
import hashlib
import heapq
import json
import math
import os
import random
import threading
import time
from array import array

from PIL import Image, ImageDraw

CELL_M = 6.0
M_LAT = 111320.0                      # metres per degree of latitude
MAX_CELLS = 700_000                   # cap so a huge play field cannot eat all memory
BLOCKED, NORMAL, BRUSH = 0, 1, 2

# Illustrative game speeds in m/s, not physiological estimates.
PACE_SPEEDS = {'slow': 0.8, 'walk': 1.4, 'jog': 2.4}
DEFAULT_PACE = {'easy': 'slow', 'medium': 'walk', 'hard': 'jog', 'custom': 'walk'}
SPEEDS = {difficulty: PACE_SPEEDS[pace] for difficulty, pace in DEFAULT_PACE.items()}
BRUSH_SPEED_FACTOR = 0.5              # through bushes: half speed

WALKABLE_HIGHWAYS = {
    'footway', 'path', 'pedestrian', 'cycleway', 'steps', 'track', 'service', 'residential', 'living_street',
    'unclassified', 'tertiary', 'tertiary_link', 'secondary', 'secondary_link', 'primary', 'primary_link',
    'road', 'bridleway', 'corridor',
}
BLOCKED_HIGHWAYS = {'motorway', 'motorway_link', 'trunk', 'trunk_link'}
BLOCKED_BARRIERS = {'fence', 'wall', 'hedge', 'retaining_wall', 'city_wall', 'ditch'}
BRUSH_NATURAL = {'wood', 'scrub', 'heath', 'wetland'}
BRUSH_LANDUSE = {'forest'}
WATER_LINES_WIDE = {'river', 'canal'}
WATER_LINES_NARROW = {'stream'}


# --------------------------------------------------------------------------------------- geometry
def haversine(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def destination(lat, lon, meters, bearing_deg):
    b = math.radians(bearing_deg)
    return (lat + (meters * math.cos(b)) / M_LAT,
            lon + (meters * math.sin(b)) / (M_LAT * math.cos(math.radians(lat))))


def bbox_of(points, margin_m=150.0):
    """points: [(lat, lon)] -> (south, west, north, east) with a margin."""
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    lat_mid = (min(lats) + max(lats)) / 2
    dlat = margin_m / M_LAT
    dlon = margin_m / (M_LAT * math.cos(math.radians(lat_mid)))
    return (min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon)


# --------------------------------------------------------------------------------------- terrain
class Terrain:
    def __init__(self, bbox, cell_m=CELL_M, degraded=False):
        s, w, n, e = bbox
        self.bbox = bbox
        self.lat_n, self.lon_w = n, w
        self.kx = M_LAT * math.cos(math.radians((n + s) / 2))   # metres per degree of longitude
        width_m, height_m = (e - w) * self.kx, (n - s) * M_LAT
        cell = cell_m
        while (width_m / cell) * (height_m / cell) > MAX_CELLS:
            cell *= 1.25
        self.cell = cell
        self.w = max(1, int(math.ceil(width_m / cell)))
        self.h = max(1, int(math.ceil(height_m / cell)))
        self.cost = bytearray([NORMAL]) * (self.w * self.h)
        self.degraded = degraded         # True = map data was unavailable, everything is open ground
        self.base = None                 # ground without play-field mask, to re-apply a shrunken field

    def to_xy(self, lat, lon):
        return (math.floor((lon - self.lon_w) * self.kx / self.cell), math.floor((self.lat_n - lat) * M_LAT / self.cell))

    def to_latlon(self, x, y):
        return (self.lat_n - (y + 0.5) * self.cell / M_LAT, self.lon_w + (x + 0.5) * self.cell / self.kx)

    def inside(self, x, y):
        return 0 <= x < self.w and 0 <= y < self.h

    def at(self, x, y):
        return self.cost[y * self.w + x] if self.inside(x, y) else BLOCKED

    def nearest_walkable(self, x, y, max_r=25):
        """The closest walkable cell to (x, y) - GPS error can put someone 'in' a building or the water."""
        x = min(max(x, 0), self.w - 1)
        y = min(max(y, 0), self.h - 1)
        if self.at(x, y):
            return x, y
        for r in range(1, max_r + 1):
            best = None
            for dx in range(-r, r + 1):
                for dy in (-r, r):
                    for cx, cy in ((x + dx, y + dy), (x + dy, y + dx)):
                        if self.at(cx, cy):
                            d = (cx - x) ** 2 + (cy - y) ** 2
                            if best is None or d < best[0]:
                                best = (d, cx, cy)
            if best:
                return best[1], best[2]
        return None

    def random_walkable(self, rng, near=None, min_m=0.0, max_m=None, tries=200):
        """Random walkable cell, optionally between min_m and max_m metres from `near` (x, y)."""
        for _ in range(tries):
            if near is None:
                x, y = rng.randrange(self.w), rng.randrange(self.h)
            else:
                ang = rng.uniform(0, 2 * math.pi)
                dist = rng.uniform(min_m, max_m or min_m + 100) / self.cell
                x, y = int(near[0] + math.cos(ang) * dist), int(near[1] + math.sin(ang) * dist)
            if self.at(x, y):
                return x, y
        return None


# --------------------------------------------------------------------------------------- map download
def overpass_query(bbox):
    s, w, n, e = bbox
    b = f'({s:.6f},{w:.6f},{n:.6f},{e:.6f})'
    return (
        '[out:json][timeout:40];('
        f'way["natural"~"^(water|wood|scrub|heath|wetland)$"]{b};'
        f'way["landuse"~"^(forest|reservoir|basin)$"]{b};'
        f'way["waterway"~"^(river|riverbank|stream|canal)$"]{b};'
        f'way["building"]{b};'
        f'way["highway"]{b};'
        f'way["barrier"~"^(fence|wall|hedge|retaining_wall|city_wall|ditch)$"]{b};'
        f'way["access"~"^(private|no)$"]{b};'
        f'way["leisure"~"^(park|recreation_ground|pitch|playground)$"]{b};'
        f'way["landuse"~"^(grass|village_green|recreation_ground)$"]{b};'
        f'relation["type"="multipolygon"]["leisure"~"^(park|recreation_ground|pitch|playground)$"]{b};'
        f'relation["type"="multipolygon"]["landuse"~"^(grass|village_green|recreation_ground)$"]{b};'
        f'node["barrier"~"^(gate|lift_gate|kissing_gate|stile|entrance)$"]{b};'
        f'node["railway"~"^(crossing|level_crossing)$"]{b};'
        f'way["railway"~"^(rail|light_rail|narrow_gauge|preserved)$"]{b};'
        f'relation["type"="multipolygon"]["natural"~"^(water|wood|scrub|heath|wetland)$"]{b};'
        f'relation["type"="multipolygon"]["landuse"~"^(forest|reservoir|basin)$"]{b};'
        f'relation["type"="multipolygon"]["building"]{b};'
        ');out geom;')


def disk_cached(cache_dir, key, make, ttl=7 * 86400):
    """Map elements of make(), kept on disk: the same play field is reused for days. Without cache_dir: just make()."""
    if not cache_dir:
        return make()
    path = os.path.join(cache_dir, hashlib.sha1(('v2' + key).encode()).hexdigest()[:20] + '.json')
    if os.path.isfile(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    elements = make()
    os.makedirs(cache_dir, exist_ok=True)
    try:
        for old in os.scandir(cache_dir):                             # fields nobody plays any more
            if time.time() - old.stat().st_mtime > 4 * ttl:
                os.remove(old.path)
    except OSError:                                                   # another game was cleaning up as well
        pass
    part = f'{path}.{os.getpid()}-{threading.get_ident()}'            # never leave half a file for another game
    with open(part, 'w', encoding='utf-8') as fh:
        json.dump(elements, fh)
    os.replace(part, path)
    return elements


def fetch_elements(bbox, overpass_url, cache_dir=None, ttl=7 * 86400, http_post=None, timeout=60, query=None):
    """Overpass JSON elements for a bbox, cached on disk."""
    query = query or overpass_query(bbox)
    return disk_cached(cache_dir, query, lambda: _ask_overpass(overpass_url, query, http_post, timeout), ttl)


def _ask_overpass(overpass_url, query, http_post, timeout):
    if http_post is None:
        import requests
        http_post = requests.post
    resp = http_post(overpass_url, data={'data': query}, timeout=timeout,
                     headers={'User-Agent': 'VenTrax-GPS bots (self-hosted game)'})
    resp.raise_for_status()
    data=resp.json()
    if data.get('remark') or not isinstance(data.get('elements'), list):
        raise ValueError('Incomplete Overpass response')
    elements = data['elements']
    if not elements:
        raise ValueError('No map data returned')
    return elements


def _geom(el):
    return [(p['lat'], p['lon']) for p in el.get('geometry', []) if p]


def assemble_rings(segments):
    """Join way pieces of a multipolygon into closed rings (greedy, by matching end points)."""
    segs = [list(s) for s in segments if len(s) >= 2]
    rings = []
    while segs:
        ring = segs.pop()
        changed = True
        while changed and ring[0] != ring[-1]:
            changed = False
            for i, s in enumerate(segs):
                if s[0] == ring[-1]:
                    ring += s[1:]
                elif s[-1] == ring[-1]:
                    ring += s[::-1][1:]
                elif s[-1] == ring[0]:
                    ring = s[:-1] + ring
                elif s[0] == ring[0]:
                    ring = s[::-1][:-1] + ring
                else:
                    continue
                segs.pop(i)
                changed = True
                break
        if len(ring) >= 4 and ring[0] == ring[-1]:
            rings.append(ring)
    return rings


def draw_forbidden(t, img, forbidden):
    """Block the play field's forbidden areas (circles and corridor lines) so bots stay out of them."""
    d = ImageDraw.Draw(img)
    for it in forbidden or []:
        if it.get('type') == 'circle':
            cx, cy = t.to_xy(it['lat'], it['lng'])
            r = it['radius'] / t.cell
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=BLOCKED)
        elif it.get('type') == 'line':
            xy = [t.to_xy(p['lat'], p['lng']) for p in it['points']]
            d.line(xy, fill=BLOCKED, width=max(1, int(round(it['width'] / t.cell))))


def build_terrain(elements, bbox, playfield=None, cell_m=CELL_M, forbidden=None, mapped_only=False):
    """Draw OSM elements onto a Terrain. playfield: [(lat, lon)] polygon, everything outside is blocked."""
    t = Terrain(bbox, cell_m)
    img = Image.new('L', (t.w, t.h), NORMAL)
    draw = ImageDraw.Draw(img)

    def px(points):
        return [t.to_xy(lat, lon) for lat, lon in points]

    def poly(points, value):
        xy = px(points)
        if len(xy) >= 3:
            draw.polygon(xy, fill=value, outline=value)

    def line(points, value, width=1):
        xy = px(points)
        if len(xy) >= 2:
            draw.line(xy, fill=value, width=width)

    brush_polys, block_polys, inner_polys = [], [], []
    water_lines, rail_lines, bad_roads, walk_lines = [], [], [], []
    barriers, restricted_polys, restricted_lines, crossings, open_polys = [], [], [], [], []

    for el in elements:
        tags = el.get('tags') or {}
        kind = None
        accessible = tags.get('foot') not in ('no', 'private') and (tags.get('access') not in ('no', 'private') or tags.get('foot') in ('yes','designated','permissive'))
        if el.get('type') == 'node':
            if accessible and 'lat' in el and 'lon' in el and (tags.get('barrier') in ('gate','kissing_gate','stile','entrance','lift_gate') or tags.get('railway') in ('crossing','level_crossing')):
                crossings.append((el['lat'],el['lon']))
            continue
        if tags.get('natural') in BRUSH_NATURAL and tags.get('natural') != 'water' or tags.get('landuse') in BRUSH_LANDUSE:
            kind = 'brush'
        if tags.get('leisure') in ('park','recreation_ground','pitch','playground') or tags.get('landuse') in ('grass','village_green','recreation_ground'):
            kind='open'
        if tags.get('natural') == 'water' or (mapped_only and tags.get('natural')=='wetland') or tags.get('landuse') in ('reservoir', 'basin') \
                or tags.get('waterway') == 'riverbank' or 'building' in tags:
            kind = 'block'

        if el.get('type') == 'relation':
            outers, inners = [], []
            for m in el.get('members', []):
                g = _geom(m)
                if m.get('role') == 'inner':
                    inners.append(g)
                elif m.get('role') in ('outer', ''):
                    outers.append(g)
            for ring in assemble_rings(outers):
                if not accessible: restricted_polys.append(ring)
                elif kind=='brush': brush_polys.append(ring)
                elif kind=='block': block_polys.append(ring)
                elif kind=='open': open_polys.append(ring)
            if kind=='block':
                inner_polys += assemble_rings(inners)
            continue

        g = _geom(el)
        if len(g) < 2:
            continue
        closed = g[0] == g[-1] and len(g) >= 4
        hw, rw, ww = tags.get('highway'), tags.get('railway'), tags.get('waterway')
        if tags.get('barrier') in BLOCKED_BARRIERS:
            barriers.append(g)
        elif not accessible and closed and not hw:
            restricted_polys.append(g)
        elif hw:
            if hw in BLOCKED_HIGHWAYS:
                bad_roads.append(g)
            elif not accessible:
                restricted_lines.append(g)
            elif hw in WALKABLE_HIGHWAYS:
                bridge=tags.get('bridge') not in (None, 'no') or tags.get('tunnel') not in (None, 'no')
                walk_lines.append((g,bridge))
        elif rw:
            if tags.get('tunnel') != 'yes':
                rail_lines.append(g)
        elif ww in WATER_LINES_WIDE | WATER_LINES_NARROW:
            if tags.get('tunnel') != 'yes' and tags.get('culvert') != 'yes':
                water_lines.append((g, 3 if ww in WATER_LINES_WIDE else 1))
        elif kind and closed:
            (brush_polys if kind=='brush' else open_polys if kind=='open' else block_polys).append(g)

    for ring in brush_polys:
        poly(ring, BRUSH)
    for ring in block_polys:
        poly(ring, BLOCKED)
    for ring in inner_polys:
        poly(ring, NORMAL)                      # islands / courtyards inside a lake or building
    for g, width in water_lines:
        line(g, BLOCKED, width)
    for g in rail_lines:
        line(g, BLOCKED, 1)
    for g in bad_roads:
        line(g, BLOCKED, 2)
    # Only explicit bridges/tunnels may cross known water. Ordinary paths improve
    # passable terrain but cannot erase a lake or building just because their pixels overlap.
    walk_mask = Image.new('L',(t.w,t.h),0)
    wm = ImageDraw.Draw(walk_mask)
    allowed_mask=Image.new('L',(t.w,t.h),0)
    am=ImageDraw.Draw(allowed_mask)
    for ring in open_polys+brush_polys:
        if len(ring)>=3: am.polygon(px(ring),fill=255)
    for g, bridge in walk_lines:
        # Two-pixel raster width maintains connectivity on diagonal footpaths.
        width=2 if mapped_only else 1
        am.line(px(g),fill=255,width=width)
        if bridge:
            line(g,NORMAL,width)
        else:
            wm.line(px(g), fill=255, width=width)
    ground=bytearray(img.tobytes())
    for i, mask in enumerate(walk_mask.tobytes()):
        if mask and ground[i] != BLOCKED:
            ground[i] = NORMAL
    img=Image.frombytes('L',(t.w,t.h),bytes(ground))
    draw=ImageDraw.Draw(img)
    for g in barriers:
        line(g,BLOCKED,1)
    # A mapped public crossing is the only opening carved through a mapped barrier.
    for lat,lon in crossings:
        x,y=t.to_xy(lat,lon)
        if t.inside(x,y):
            draw.point((x,y),fill=NORMAL)
    for ring in restricted_polys:
        poly(ring,BLOCKED)
    for g in restricted_lines:
        line(g,BLOCKED,1)
    if mapped_only:
        img=Image.composite(img,Image.new('L',(t.w,t.h),BLOCKED),allowed_mask)

    t.base = bytes(img.tobytes())
    if playfield and len(playfield) >= 3:
        mask = Image.new('L', (t.w, t.h), 0)
        ImageDraw.Draw(mask).polygon(px(playfield), fill=255, outline=255)
        img = Image.composite(img, Image.new('L', (t.w, t.h), BLOCKED), mask)

    draw_forbidden(t, img, forbidden)
    t.cost = bytearray(img.tobytes())
    return t


def apply_field(t, playfield, forbidden=None):
    """Re-apply a (shrunken) play field and forbidden areas onto the ground without downloading anything."""
    if t.base is None:
        return
    img = Image.frombytes('L', (t.w, t.h), t.base)
    if playfield and len(playfield) >= 3:
        mask = Image.new('L', (t.w, t.h), 0)
        ImageDraw.Draw(mask).polygon([t.to_xy(a, b) for a, b in playfield], fill=255, outline=255)
        img = Image.composite(img, Image.new('L', (t.w, t.h), BLOCKED), mask)
    draw_forbidden(t, img, forbidden)
    t.cost = bytearray(img.tobytes())


def open_terrain(bbox, playfield=None, forbidden=None):
    """Fallback when no map data is available: open ground (still limited to the play field)."""
    t = Terrain(bbox, degraded=True)
    t.base = bytes(t.cost)
    if playfield and len(playfield) >= 3:
        img = Image.new('L', (t.w, t.h), BLOCKED)
        ImageDraw.Draw(img).polygon([t.to_xy(a, b) for a, b in playfield], fill=NORMAL, outline=NORMAL)
        draw_forbidden(t, img, forbidden)
        t.cost = bytearray(img.tobytes())
    elif forbidden:
        img=Image.frombytes('L',(t.w,t.h),bytes(t.cost))
        draw_forbidden(t,img,forbidden)
        t.cost=bytearray(img.tobytes())
    return t


def load_terrain(bbox, overpass_url, playfield=None, cache_dir=None, http_post=None, forbidden=None):
    """Terrain from OpenStreetMap, or open ground (degraded=True) if the download fails."""
    try:
        t=build_terrain(fetch_elements(bbox, overpass_url, cache_dir, http_post=http_post), bbox, playfield, forbidden=forbidden, mapped_only=True)
        if not any(t.cost): t.degraded=True
        return t
    except Exception:
        return open_terrain(bbox, playfield, forbidden)


# --------------------------------------------------------------------------------------- routes
_DIRS = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
         (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]


def astar(t, start, goal, max_nodes=250_000, brush_weight=2.0):
    """Cheapest walking route as a list of cells, or None. Brush counts double, blocked cells never,
    and diagonal steps may not squeeze between two blocked cells."""
    if not (t.at(*start) and t.at(*goal)):
        return None
    if start == goal:
        return [start]
    w = t.w
    sx, sy = start
    gx, gy = goal
    g = array('f', [float('inf')]) * (w * t.h)
    parent = array('i', [-1]) * (w * t.h)
    s_idx, g_idx = sy * w + sx, gy * w + gx
    g[s_idx] = 0.0

    def h(x, y):
        dx, dy = abs(x - gx), abs(y - gy)
        return (dx + dy) + (1.4142 - 2) * min(dx, dy)

    heap = [(h(sx, sy), s_idx)]
    cost = t.cost
    expanded = 0
    while heap:
        f, idx = heapq.heappop(heap)
        if idx == g_idx:
            out = []
            while idx != -1:
                out.append((idx % w, idx // w))
                idx = parent[idx]
            return out[::-1]
        x, y = idx % w, idx // w
        if f - h(x, y) > g[idx] + 1e-2:
            continue
        expanded += 1
        if expanded > max_nodes:
            return None
        for dx, dy, step in _DIRS:
            nx, ny = x + dx, y + dy
            if not (0 <= nx < w and 0 <= ny < t.h):
                continue
            c = cost[ny * w + nx]
            if not c:
                continue
            if dx and dy and (not cost[y * w + nx] and not cost[ny * w + x]):
                continue                        # no squeezing through a diagonal gap
            nidx = ny * w + nx
            ng = g[idx] + step * (brush_weight if c == BRUSH else 1.0)
            if ng < g[nidx]:
                g[nidx] = ng
                parent[nidx] = idx
                heapq.heappush(heap, (ng + h(nx, ny), nidx))
    return None


def segment_clear(t, start_ll, goal_ll):
    """Short tag check: do not catch through a mapped wall or water."""
    dist=haversine(*start_ll,*goal_ll)
    steps=max(1,int(math.ceil(dist/max(0.5,t.cell/3))))
    for i in range(steps+1):
        f=i/steps
        p=tuple(a+(b-a)*f for a,b in zip(start_ll,goal_ll))
        if not t.at(*t.to_xy(*p)): return False
    return True


def route_length(cells):
    return sum(math.hypot(a[0]-b[0],a[1]-b[1]) for a,b in zip(cells,cells[1:]))


def route_latlon(t, start_ll, goal_ll, difficulty='medium', rng=None):
    """Walking route between two coordinates as [(lat, lon, speed_factor)] or None."""
    s = t.nearest_walkable(*t.to_xy(*start_ll))
    e = t.nearest_walkable(*t.to_xy(*goal_ll))
    if not s or not e:
        return None
    cells = astar(t, s, e, brush_weight=1.0 if difficulty=='hard' else 2.0)
    if cells and difficulty=='easy' and rng and len(cells)*t.cell>=75:
        # Pick an intermediate waypoint on a walkable side of the direct route.
        # Both legs must exist; prefer a modest real detour rather than a straight
        # line through an obstacle, and fall back to the valid route if needed.
        direct_length = route_length(cells)
        mid = cells[len(cells)//2]
        for _ in range(5):
            via=t.random_walkable(rng,near=mid,min_m=30,max_m=min(120,max(40,direct_length*t.cell*.45)),tries=20)
            if not via: continue
            a=astar(t,s,via); b=astar(t,via,e) if a else None
            if a and b:
                detour=a+b[1:]
                extra=route_length(detour)
                if direct_length*1.15<=extra<=direct_length*2.0:
                    cells=detour
                    break
    if not cells:
        return None
    return [(*t.to_latlon(x, y), BRUSH_SPEED_FACTOR if t.at(x, y) == BRUSH else 1.0) for x, y in cells]


# --------------------------------------------------------------------------------------- brain
class Bot:
    """One bot walking along a route. All times in seconds, positions in degrees."""

    def __init__(self, user_id, role, lat, lon, difficulty='medium', seed=None, pace=None):
        self.user_id, self.role = user_id, role
        self.lat, self.lon = lat, lon
        self.difficulty = difficulty if difficulty in SPEEDS else 'medium'
        self.pace = pace if pace in PACE_SPEEDS else DEFAULT_PACE[self.difficulty]
        self.speed = PACE_SPEEDS[self.pace]
        self.route = []              # [(lat, lon, factor)]
        self.next_i = 0
        self.replan_at = 0.0
        self.rng = random.Random(seed)
        self.moved_m = 0.0
        self.last_speed = 0.0

    def set_route(self, route):
        self.route = route or []
        self.next_i = 0 if self.route else len(self.route)

    def walk(self, dt):
        """Advance along the route for dt seconds. Returns metres moved."""
        budget, moved = dt, 0.0
        while budget > 1e-6 and self.next_i < len(self.route):
            tlat, tlon, factor = self.route[self.next_i]
            seg = haversine(self.lat, self.lon, tlat, tlon)
            v = self.speed * factor
            need = seg / v if v else 0
            if need <= budget:
                self.lat, self.lon = tlat, tlon
                budget -= need
                moved += seg
                self.next_i += 1
            else:
                f = (v * budget) / seg
                self.lat += (tlat - self.lat) * f
                self.lon += (tlon - self.lon) * f
                moved += v * budget
                budget = 0
        self.moved_m += moved
        self.last_speed = moved / dt if dt else 0.0
        return moved

    @property
    def arrived(self):
        return self.next_i >= len(self.route)


def pick_flee_goals(t, bot, hunters, rng, tries=60, radius_m=450):
    """Spot on the map that is far from every hunter and not too far for the bot to reach."""
    here = t.to_xy(bot.lat, bot.lon)
    base = min((haversine(bot.lat, bot.lon, h[0], h[1]) for h in hunters), default=0.0)
    candidates = {}
    for _ in range(tries):
        c = t.random_walkable(rng, near=here, min_m=60, max_m=radius_m)
        if not c:
            continue
        lat, lon = t.to_latlon(*c)
        d_h = min((haversine(lat, lon, h[0], h[1]) for h in hunters), default=base + 100)
        if d_h < base:                       # never run towards the hunters
            continue
        score = d_h - 0.25 * haversine(bot.lat, bot.lon, lat, lon)
        candidates[(lat,lon)]=score
    return sorted(candidates,key=candidates.get,reverse=True)


def plan(t, bot, others, now, rng=None):
    """Decide (and compute) a new route for a bot when it is time to.
    others: for a runner = hunter positions [(lat, lon)], for a hunter = runner positions."""
    rng = rng or bot.rng
    if now < bot.replan_at:
        return False
    if bot.role == 'hunter':
        if not others:
            bot.set_route([]); bot.replan_at = now + 10
            return True
        targets=sorted(others,key=lambda p:haversine(bot.lat,bot.lon,*p))
        route=None
        target=targets[0]
        for target in targets[:4]:
            route=route_latlon(t,(bot.lat,bot.lon),target,bot.difficulty,rng)
            if route: break
        bot.set_route(route)
        near=haversine(bot.lat,bot.lon,*target)<40
        bot.replan_at=now+((5 if near else 45) if bot.difficulty=='easy' else (3 if near else 8) if bot.difficulty=='hard' else (3 if near else 12))
        return True
    # Try several nearby escape destinations, not only the most promising
    # point in a potentially disconnected component of the walking map.
    goals=pick_flee_goals(t,bot,others,rng,tries=20 if bot.difficulty=='easy' else 100 if bot.difficulty=='hard' else 60) if others else []
    if not goals:
        for _ in range(6):
            c=t.random_walkable(rng,near=t.to_xy(bot.lat,bot.lon),min_m=40,max_m=200)
            if c: goals.append(t.to_latlon(*c))
    route=None
    for goal in goals[:6]:
        route=route_latlon(t,(bot.lat,bot.lon),goal,bot.difficulty,rng)
        if route: break
    bot.set_route(route)
    bot.replan_at=now+((45 if bot.difficulty=='easy' else 15 if bot.difficulty=='hard' else 25) if route else 8)
    return True
