"""Reading paths and water out of OpenStreetMap vector tiles. The tiles are made here, no network."""
import gzip
import random

import pytest

import ground
import tiles
import zone
from bots import bbox_of

LAT, LON = 51.9750, 5.7400
KX = zone._kx(LAT)
BBOX = bbox_of([(LAT, LON)], margin_m=450)


# -- a tiny writer of the vector tile format ---------------------------------------------------------------------

def varint(n):
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def zigzag(n):
    return n * 2 if n >= 0 else -n * 2 - 1


def geometry(parts, closed):
    out, x, y = [], 0, 0
    for part in parts:
        pts = part[:-1] if closed else part
        for i, (px, py) in enumerate(pts):
            if i < 2:
                out.append(1 << 3 | 1 if i == 0 else (len(pts) - 1) << 3 | 2)
            out += [zigzag(px - x), zigzag(py - y)]
            x, y = px, py
        if closed:
            out.append(1 << 3 | 7)
    return b"".join(varint(n) for n in out)


def layer(name, features, extent=4096):
    keys, values, body = [], [], b""
    for kind, tags, parts in features:
        pairs = []
        for k, v in tags.items():
            v = field(5, v) if isinstance(v, int) else field(1, v.encode())
            for seen, item in ((keys, k), (values, v)):
                if item not in seen:
                    seen.append(item)
            pairs += [keys.index(k), values.index(v)]
        body += field(2, field(2, b"".join(map(varint, pairs))) + field(3, kind) + field(4, geometry(parts, kind == 3)))
    return field(3, field(1, name.encode()) + body + b"".join(field(3, k.encode()) for k in keys)
                 + b"".join(field(4, v) for v in values) + field(5, extent) + field(15, 2))


# -- a park around LAT, LON, in metres east and north --------------------------------------------------------------

def square(x, y, half, hole=False):
    pts = [(x - half, y + half), (x + half, y + half), (x + half, y - half), (x - half, y - half), (x - half, y + half)]
    return pts[::-1] if hole else pts


PARK = [
    ("water", 3, {"class": "lake"}, [square(150, 0, 80), square(150, 0, 30, hole=True)]),     # a pond with an island
    ("water", 3, {"class": "lake", "brunnel": "tunnel"}, [square(-300, -300, 50)]),           # water under the ground
    ("waterway", 2, {"class": "ditch"}, [[(-440, 100), (440, 100)]]),
    ("waterway", 2, {"class": "stream", "brunnel": "tunnel"}, [[(-440, -200), (440, -200)]]),
    ("landcover", 3, {"class": "wetland", "subclass": "swamp"}, [square(-300, 300, 60)]),
    ("landcover", 3, {"class": "grass"}, [square(0, 0, 400)]),
    ("transportation", 2, {"class": "path", "subclass": "footway"}, [[(-440, 0), (440, 0)], [(0, -440), (0, 440)]]),
    ("transportation", 2, {"class": "path", "subclass": "footway", "brunnel": "bridge"}, [[(-440, 50), (440, 50)]]),
    ("transportation", 2, {"class": "path", "subclass": "steps"}, [[(-440, 60), (440, 60)]]),
    ("transportation", 2, {"class": "service", "service": "driveway"}, [[(-440, 70), (440, 70)]]),
    ("transportation", 2, {"class": "track", "access": "no"}, [[(-440, 200), (440, 200)]]),
    ("transportation", 2, {"class": "secondary", "ramp": 1}, [[(-300, -440), (-300, 440)]]),
    ("transportation", 3, {"class": "path", "subclass": "pedestrian"}, [square(300, 300, 40)]),
    ("poi", 1, {"class": "bench"}, [[(0, 0)]]),
]


def tile(x, y, park=PARK, pack=gzip.compress):
    def units(point):
        fx, fy = tiles._tile_xy(LAT + point[1] / zone.M_LAT, LON + point[0] / KX)
        return round((fx - x) * 4096), round((fy - y) * 4096)
    layers = {}
    for name, kind, tags, parts in park:
        layers.setdefault(name, []).append((kind, tags, [[units(p) for p in part] for part in parts]))
    return pack(b"".join(layer(name, features) for name, features in layers.items()))


class Server:
    """Map server with a TileJSON address, like OpenFreeMap."""

    def __init__(self, broken=(), **kw):
        self.calls, self.broken, self.kw = [], broken, kw

    def __call__(self, url, **kw):
        self.calls.append(url)
        self.url = url
        return self

    def raise_for_status(self):
        if any(part in self.url for part in self.broken):
            raise OSError("503")

    def json(self):
        return {"tiles": ["https://t.test/v7/{z}/{x}/{y}.pbf"]}

    @property
    def content(self):
        x, y = self.url[:-4].split("/")[-2:]
        return tile(int(x), int(y), **self.kw)


def here(x, y):
    return LAT + y / zone.M_LAT, LON + x / KX


def xy(spot):
    return (spot[1] - LON) * KX, (spot[0] - LAT) * zone.M_LAT


@pytest.mark.parametrize("pack", [gzip.compress, bytes])
def test_paths_and_water_out_of_map_tiles(pack):
    server = Server(pack=pack)
    g = ground.load(BBOX, "https://t.test/planet", "", http_get=server)
    assert server.calls[0] == "https://t.test/planet"
    assert sorted(server.calls[1:]) == sorted(f"https://t.test/v7/14/{x}/{y}.pbf" for x, y in tiles.tiles_of(BBOX))
    for spot, wet in ((here(100, 60), True), (here(150, 0), False), (here(0, 100), True), (here(-300, 300), True),
                      (here(-300, -300), False), (here(0, -200), False), (here(0, 50), False)):
        assert g.in_water(*spot) == wet, xy(spot)
    rng, seen = random.Random(5), []
    for _ in range(300):
        x, y = xy(g.spot(rng=rng))
        seen.append((x, y))
        assert min(abs(x), abs(y)) < 1, "on one of the two footpaths; not on the bridge, steps, driveway or closed track"
        assert abs(y - 100) > 2 + 7, "ditch"
        assert not (70 - 7 < x < 120 + 7 or 180 - 7 < x < 230 + 7), "pond"
        assert not -300 - 11 < x < -300 + 11, "busy road"
    assert any(x > 240 for x, y in seen) and any(130 < x < 170 for x, y in seen) and any(y < -210 for x, y in seen)


def test_only_what_touches_the_area_is_kept():
    small = bbox_of([here(-420, 420)], margin_m=15)
    x, y = map(int, tiles._tile_xy(*here(-420, 420)))
    assert tiles.elements_of(tile(x, y), x, y, small) == []
    assert len(tiles.elements_of(tile(x, y), x, y, BBOX)) > 5


def test_half_a_map_is_no_map():
    x, y = tiles.tiles_of(BBOX)[-1]
    with pytest.raises(OSError):
        tiles.fetch(BBOX, "https://t.test/planet", http_get=Server(broken=[f"/{x}/{y}.pbf"]))
    with pytest.raises((ValueError, IndexError)):
        tiles.elements_of(tile(x, y, pack=bytes)[:-40], x, y, BBOX)
    with pytest.raises(ValueError):
        tiles.fetch(BBOX, "https://t.test/{z}/{x}/{y}.pbf", http_get=Server(park=[]))
    with pytest.raises(ValueError):
        tiles.fetch((50.0, 3.0, 53.0, 7.0), "https://t.test/planet", http_get=Server())


def test_overpass_is_the_spare_and_answers_stay_on_disk(tmp_path):
    asked = []

    class Overpass:
        def raise_for_status(self): pass
        def json(self): return {"elements": [{"type": "way", "tags": {"highway": "path"}, "geometry": [
            {"lat": LAT, "lon": LON - 400 / KX}, {"lat": LAT, "lon": LON + 400 / KX}]}]}

    def post(url, data, **kw):
        asked.append(url)
        return Overpass()
    down, up = Server(broken=["planet"]), Server()
    for _ in range(2):
        g = ground.load(BBOX, "https://t.test/planet", "https://o.test", str(tmp_path), http_get=down, http_post=post)
        assert abs(xy(g.spot())[1]) < 1
    assert asked == ["https://o.test"] and len(down.calls) == 2                       # the tiles get a new chance every time
    for _ in range(2):
        g = ground.load(BBOX, "https://t.test/planet", "https://o.test", str(tmp_path), http_get=up, http_post=post)
        assert g.in_water(*here(100, 60))
    assert len(asked) == 1 and up.calls.count("https://t.test/planet") == 1
    assert len(list(tmp_path.iterdir())) == 2
