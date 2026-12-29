"""Where may a lootbox, shelter or mission point lie? On a public path, never in the water.

OpenStreetMap data of the play area (map tiles, or the Overpass API as a spare) tells where the paths, quiet
streets and the water are:
  1. a spot lies on a path or quiet street, at least WATER_MARGIN_M from water, away from railways and busy
     roads, and never on a bridge, in a tunnel or on private ground;
  2. a field with hardly any path in it (a big lawn, a heath) uses any dry ground instead.

Pure functions on local metres (shapely), no Flask or database, so it can be tested on its own.
OpenStreetMap can miss a small ditch or a closed path: this is a game aid, not a guarantee.
"""
import math
import random

from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.ops import unary_union

import tiles
from bots import M_LAT, assemble_rings, disk_cached, fetch_elements

WATER_MARGIN_M = 8            # keep this far from the water's edge (you open a box from 10 m)
EDGE_M = 5                    # keep this far inside the edge of the field and out of forbidden areas
MIN_PATH_M = 150              # fewer metres of path than this inside the field: use any dry ground
PATHS = {'footway', 'path', 'pedestrian', 'living_street', 'residential', 'track', 'bridleway', 'cycleway',
         'service', 'unclassified'}
PRIVATE_SERVICE = {'driveway', 'parking_aisle', 'drive-through', 'emergency_access'}
BUSY_ROADS = {'motorway': 30, 'motorway_link': 20, 'trunk': 25, 'trunk_link': 20, 'primary': 12, 'primary_link': 12,
              'secondary': 12, 'secondary_link': 12, 'tertiary': 8, 'tertiary_link': 8}      # metres to stay away
RAIL_M = 12
WATER_LINES = {'river': 12, 'canal': 10, 'stream': 3, 'ditch': 2, 'drain': 2}                # half the width


def query(bbox):
    s, w, n, e = bbox
    b = f'({s:.6f},{w:.6f},{n:.6f},{e:.6f})'
    return ('[out:json][timeout:40];('
            f'way["highway"]{b};'
            f'way["natural"~"^(water|wetland)$"]{b};'
            f'way["landuse"~"^(reservoir|basin)$"]{b};'
            f'way["waterway"~"^(river|riverbank|stream|canal|ditch|drain|dock)$"]{b};'
            f'way["railway"~"^(rail|light_rail|narrow_gauge|preserved)$"]{b};'
            f'relation["type"="multipolygon"]["natural"~"^(water|wetland)$"]{b};'
            f'relation["type"="multipolygon"]["landuse"~"^(reservoir|basin)$"]{b};'
            ');out geom;')


def fetch(bbox, tiles_url, overpass_url, cache_dir=None, http_get=None, http_post=None):
    """Map elements of a bbox (south, west, north, east), kept on disk. Raises when no map server answers."""
    try:
        return disk_cached(cache_dir, f'tiles {bbox}', lambda: tiles.fetch(bbox, tiles_url, http_get))
    except Exception as no_tiles:
        try:
            return fetch_elements(bbox, overpass_url, cache_dir, http_post=http_post, query=query(bbox))
        except Exception as no_overpass:
            raise RuntimeError(f'map tiles: {no_tiles}; Overpass: {no_overpass}') from no_overpass


def load(bbox, *servers, **kw):
    """Ground of a bbox; same arguments as fetch()."""
    return Ground(fetch(bbox, *servers, **kw), bbox)


def _is_water(tags):
    return (tags.get('natural') in ('water', 'wetland') or tags.get('landuse') in ('reservoir', 'basin')
            or tags.get('waterway') in ('riverbank', 'dock'))


def _over_or_under(tags):
    return any(tags.get(k) not in (None, 'no') for k in ('bridge', 'tunnel', 'covered', 'indoor'))


def _walkable(tags):
    """A public path you can stand on: no bridge or tunnel, no road crossing, no ford, no private drive."""
    if _over_or_under(tags) or tags.get('ford') not in (None, 'no'):
        return False
    if 'crossing' in (tags.get('footway'), tags.get('cycleway'), tags.get('path')) or tags.get('service') in PRIVATE_SERVICE:
        return False
    allowed_on_foot = tags.get('foot') in ('yes', 'designated', 'permissive')
    return tags.get('foot') not in ('no', 'private') and (allowed_on_foot or tags.get('access') not in ('no', 'private'))


def _parts(geom, kind):
    """The non-empty lines or polygons inside any shapely geometry."""
    return [g for g in getattr(geom, 'geoms', [geom]) if g.geom_type == kind and not g.is_empty]


class Ground:
    def __init__(self, elements, bbox):
        s, w, n, e = bbox
        self.lat0, self.lng0 = (s + n) / 2, (w + e) / 2
        self.kx = M_LAT * math.cos(math.radians(self.lat0))
        self.area = box(*self.xy(s, w), *self.xy(n, e))
        paths, water, keep_off = [], [], []
        for el in elements:
            tags = el.get('tags') or {}
            if el.get('type') == 'relation':
                if _is_water(tags):
                    water.append(self._multipolygon(el))
                continue
            pts = self._points(el)
            if len(pts) < 2:
                continue
            road, stream = tags.get('highway'), tags.get('waterway')
            if road:
                if road in BUSY_ROADS:
                    if tags.get('tunnel') in (None, 'no'):
                        keep_off.append(LineString(pts).buffer(BUSY_ROADS[road]))
                elif road in PATHS and _walkable(tags):
                    paths.append(LineString(pts))
            elif tags.get('railway'):
                if tags.get('tunnel') in (None, 'no'):
                    keep_off.append(LineString(pts).buffer(RAIL_M))
            elif _is_water(tags) and len(pts) >= 4 and pts[0] == pts[-1]:
                water.append(Polygon(pts).buffer(0))
            elif stream in WATER_LINES and tags.get('tunnel') in (None, 'no'):
                water.append(LineString(pts).buffer(WATER_LINES[stream]))
        self.water = unary_union(water)
        off_limits = unary_union([self.water.buffer(WATER_MARGIN_M), *keep_off])
        self.dry = self.area.difference(off_limits)
        self.paths = MultiLineString(paths).intersection(self.dry)
        self._last = None

    def xy(self, lat, lng):
        return ((lng - self.lng0) * self.kx, (lat - self.lat0) * M_LAT)

    def latlng(self, point):
        return round(self.lat0 + point.y / M_LAT, 7), round(self.lng0 + point.x / self.kx, 7)

    def _points(self, el):
        return [self.xy(p['lat'], p['lon']) for p in el.get('geometry') or [] if p]

    def _multipolygon(self, el):
        rings = {'outer': [], 'inner': []}
        for m in el.get('members') or []:
            rings['inner' if m.get('role') == 'inner' else 'outer'].append(self._points(m))
        outer, inner = (unary_union([Polygon(r).buffer(0) for r in assemble_rings(rings[k])]) for k in ('outer', 'inner'))
        return outer.difference(inner)

    def in_water(self, lat, lng):
        return self.water.covers(Point(self.xy(lat, lng)))

    def _field(self, field, forbidden):
        """The part of the map a spot may lie in: inside the play field, out of the forbidden areas."""
        shape = self.area
        if field:
            poly = Polygon([self.xy(p['lat'], p['lng']) for p in field]).buffer(0)
            inset = poly.buffer(-EDGE_M)
            shape = shape.intersection(poly if inset.is_empty else inset)
        for f in forbidden or []:
            if f.get('type') == 'circle':
                no_go = Point(self.xy(f['lat'], f['lng'])).buffer(f['radius'] + EDGE_M)
            elif f.get('type') == 'line':
                no_go = LineString([self.xy(p['lat'], p['lng']) for p in f['points']]).buffer(f['width'] / 2 + EDGE_M)
            else:
                continue
            shape = shape.difference(no_go)
        return shape

    def spot(self, field=None, forbidden=None, near=None, min_m=0, max_m=None, rng=random):
        """Random (lat, lng) to put something down, or None when there is no safe ground.
        field: [{'lat', 'lng'}], forbidden: circles and lines of the play field; near + min_m/max_m: a ring around a spot."""
        key = repr((field, forbidden, near, min_m, max_m))
        if not self._last or self._last[0] != key:                    # a game asks for the same area again and again
            shape = self._field(field, forbidden)
            if near and max_m:
                centre = Point(self.xy(*near))
                shape = shape.intersection(centre.buffer(max_m).difference(centre.buffer(min_m)))
            self._last = (key, [(g, g.length) for g in _parts(self.paths.intersection(shape), 'LineString')],
                          [(g, g.area) for g in _parts(self.dry.intersection(shape), 'Polygon')])
        lines, fields = self._last[1:]
        if sum(length for _, length in lines) >= MIN_PATH_M:
            return self.latlng(_along(lines, rng))
        if fields:
            return self.latlng(_inside(fields, rng))
        return self.latlng(_along(lines, rng)) if lines else None


def _pick(parts, rng):
    """One of [(shape, size)], a bigger one more often."""
    return rng.choices(parts, weights=[size for _, size in parts])[0]


def _along(lines, rng):
    line, length = _pick(lines, rng)
    return line.interpolate(rng.uniform(0, length))


def _inside(polygons, rng):
    poly, _ = _pick(polygons, rng)
    x0, y0, x1, y1 = poly.bounds
    for _ in range(80):
        p = Point(rng.uniform(x0, x1), rng.uniform(y0, y1))
        if poly.contains(p):
            return p
    return poly.representative_point()
