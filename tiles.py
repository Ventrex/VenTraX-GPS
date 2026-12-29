"""Paths and water of a small area, out of OpenStreetMap vector tiles (OpenFreeMap, OpenMapTiles schema).

The public Overpass servers are overloaded and not meant for apps. These tiles are: free, no key, renewed every week.
`fetch` gives the same kind of elements as Overpass, so ground.py can read both.
Only the few parts of the vector tile format we need, no extra package.
"""
import gzip
import math

ZOOM = 14                       # the most detailed level; a tile is about 1.5 km wide in the Netherlands
MAX_TILES = 200
LAYERS = {'transportation', 'water', 'waterway', 'landcover'}
BIG_ROADS = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary'}
LINE, POLYGON = 2, 3


def fetch(bbox, url, http_get=None, timeout=15):
    """Map elements of a bbox (south, west, north, east). url: a TileJSON address or a {z}/{x}/{y} template.
    Raises when anything is missing: half a map would call a pond dry ground."""
    if http_get is None:
        import requests
        http_get = requests.Session().get

    def get(address):
        r = http_get(address, timeout=timeout, headers={'User-Agent': 'VenTrax-GPS (self-hosted game)'})
        r.raise_for_status()
        return r

    wanted = tiles_of(bbox)
    if len(wanted) > MAX_TILES:
        raise ValueError(f'Area too big: {len(wanted)} map tiles')
    if '{z}' not in url:
        url = get(url).json()['tiles'][0]
    elements = []
    for x, y in wanted:
        elements += elements_of(get(url.format(z=ZOOM, x=x, y=y)).content, x, y, bbox)
    if not elements:
        raise ValueError('No map data returned')
    return elements


def _tile_xy(lat, lng):
    n = 2 ** ZOOM
    return (lng + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def _tile_corner(x, y):
    n = 2 ** ZOOM
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n)))), x / n * 360 - 180


def tiles_of(bbox):
    s, w, n, e = bbox
    (x0, y0), (x1, y1) = _tile_xy(n, w), _tile_xy(s, e)
    return [(x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]


def elements_of(data, x, y, bbox):
    """The paths, roads, railways and water of one tile that touch the bbox, as Overpass elements."""
    s, w, n, e = bbox
    (top, left), (bottom, right) = _tile_corner(x, y), _tile_corner(x + 1, y + 1)
    out = []
    for layer, extent, kind, tags, geometry in _features(data):
        tags = _osm_tags(layer, tags)
        if not tags or kind != (POLYGON if 'natural' in tags else LINE):
            continue
        parts = [[(top + (bottom - top) * py / extent, left + (right - left) * px / extent) for px, py in part]
                 for part in _parts(geometry)]
        if kind == LINE:
            out += [{'type': 'way', 'tags': tags, 'geometry': _latlon(p)} for p in parts if _touches(p, s, w, n, e)]
            continue
        for rings in _polygons(parts):
            if _touches(rings[0], s, w, n, e):
                out.append({'type': 'relation', 'tags': tags, 'members': [
                    {'type': 'way', 'role': 'inner' if i else 'outer', 'geometry': _latlon(r)} for i, r in enumerate(rings)]})
    return out


def _latlon(points):
    return [{'lat': round(lat, 7), 'lon': round(lon, 7)} for lat, lon in points]


def _touches(points, s, w, n, e):
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    return len(points) > 1 and min(lats) <= n and max(lats) >= s and min(lons) <= e and max(lons) >= w


def _osm_tags(layer, t):
    """The OpenStreetMap tags behind a tile feature, as far as ground.py looks at them. None: not needed."""
    kind, sub, tags = t.get('class'), t.get('subclass'), {}
    if layer == 'water':
        return None if t.get('brunnel') == 'tunnel' else {'natural': 'water'}
    if layer == 'landcover':
        return {'natural': 'wetland'} if kind == 'wetland' else None
    if layer == 'waterway':
        tags['waterway'] = kind
    elif kind in BIG_ROADS:
        tags['highway'] = kind + ('_link' if t.get('ramp') else '')
    elif kind == 'path':
        tags['highway'] = sub or 'path'
    elif kind in ('minor', 'service', 'track'):
        tags['highway'] = 'residential' if kind == 'minor' else kind
    elif kind == 'rail' or sub == 'light_rail':
        tags['railway'] = 'rail'
    else:
        return None
    if t.get('brunnel') in ('bridge', 'tunnel', 'ford'):
        tags[t['brunnel']] = 'yes'
    if t.get('indoor'):
        tags['indoor'] = 'yes'
    tags.update({k: t[k] for k in ('access', 'foot', 'service') if t.get(k)})
    return tags


# -- The vector tile format (protocol buffers): https://github.com/mapbox/vector-tile-spec --

def _varint(b, i):
    value = shift = 0
    while True:
        c = b[i]
        i += 1
        value |= (c & 127) << shift
        if c < 128:
            return value, i
        shift += 7


def _message(b):
    """(field number, value) of a message; a value is a number or bytes."""
    i, end = 0, len(b)
    while i < end:
        key, i = _varint(b, i)
        kind = key & 7
        if kind == 0:
            value, i = _varint(b, i)
        else:
            if kind == 2:
                size, i = _varint(b, i)
            elif kind in (1, 5):
                size = 8 if kind == 1 else 4
            else:
                raise ValueError('Not a vector tile')
            value, i = b[i:i + size], i + size
            if i > end:
                raise ValueError('Map tile cut off')
        yield key >> 3, value


def _numbers(b):
    out, i, end = [], 0, len(b)
    while i < end:
        value, i = _varint(b, i)
        out.append(value)
    return out


def _value(b):
    """Text or whole number of a tag; other kinds do not matter here."""
    for field, v in _message(b):
        if field == 1:
            return bytes(v).decode('utf-8', 'replace')
        if field in (4, 5, 7):
            return v
        if field == 6:
            return (v >> 1) ^ -(v & 1)
    return None


def _features(data):
    """(layer, extent, geometry type, tags, geometry) of every feature in the layers we need."""
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    for field, layer in _message(data):
        if field != 3:
            continue
        name, extent, keys, values, features = '', 4096, [], [], []
        for f, v in _message(layer):
            if f == 1:
                name = v.decode('utf-8', 'replace')
                if name not in LAYERS:
                    break
            elif f == 2:
                features.append(v)
            elif f == 3:
                keys.append(v.decode('utf-8', 'replace'))
            elif f == 4:
                values.append(_value(v))
            elif f == 5:
                extent = v
        if name not in LAYERS:
            continue
        for feature in features:
            part = dict(_message(feature))
            pairs = _numbers(part.get(2, b''))
            tags = {keys[k]: values[v] for k, v in zip(pairs[::2], pairs[1::2])}
            yield name, extent, part.get(3), tags, part.get(4, b'')


def _parts(geometry):
    """The lines or rings of a geometry, in tile units."""
    parts, x, y, i, numbers = [], 0, 0, 0, _numbers(geometry)
    while i < len(numbers):
        command, count = numbers[i] & 7, numbers[i] >> 3
        i += 1
        if command == 7:                                        # close the ring
            parts[-1].append(parts[-1][0])
            continue
        for _ in range(count):
            dx, dy = numbers[i], numbers[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if command == 1:                                    # move: a new part starts
                parts.append([])
            parts[-1].append((x, y))
    return parts


def _polygons(rings):
    """Group rings: an outer ring, followed by its holes. Holes run the other way round than the first ring."""
    out, outer_way = [], None
    for ring in rings:
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))
        if len(ring) < 4 or not area:
            continue
        outer_way = outer_way or area
        if area * outer_way > 0 or not out:
            out.append([ring])
        else:
            out[-1].append(ring)
    return out
