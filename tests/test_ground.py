"""Lootboxes, shelters and mission points lie on dry, public ground (map data, no network)."""
import random

import pytest

import ground
import zone
from bots import bbox_of, haversine

LAT, LON = 51.9750, 5.7400
KX = zone._kx(LAT)


def ll(x, y):
    """Local metres east / north of the centre -> the way Overpass writes a point."""
    return {"lat": LAT + y / zone.M_LAT, "lon": LON + x / KX}


def way(points, **tags):
    return {"type": "way", "tags": tags, "geometry": [ll(x, y) for x, y in points]}


def square(x, y, half):
    return [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half), (x - half, y - half)]


def make(elements, radius=400):
    pts = [(p["lat"], p["lng"]) for p in zone.regular_polygon(LAT, LON, radius)]
    return ground.Ground(elements, bbox_of(pts, margin_m=50))


FIELD = zone.regular_polygon(LAT, LON, 400, 32)
POND = way(square(150, 0, 80), natural="water")
RIVER = way([(-200, -600), (-200, 600)], waterway="river")
DITCH = way([(-600, 100), (600, 100)], waterway="ditch")
FOOTPATH = way([(-600, -50), (600, -50)], highway="footway")            # straight through the pond and across the river
STREET = way([(-50, -600), (-50, 600)], highway="residential")          # crosses the ditch


def xy(spot):
    return (spot[1] - LON) * KX, (spot[0] - LAT) * zone.M_LAT


def spots(g, n=300):
    rng = random.Random(7)
    return [g.spot(FIELD, rng=rng) for _ in range(n)]


def test_spots_lie_on_paths_and_never_in_or_right_next_to_water():
    g = make([POND, RIVER, DITCH, FOOTPATH, STREET])
    seen = spots(g)
    for s in seen:
        x, y = xy(s)
        assert min(abs(y + 50), abs(x + 50)) < 1, "on the footpath or the street"
        assert not (70 - 7 < x < 230 + 7 and -80 - 7 < y < 80 + 7), "pond"
        assert abs(x + 200) > 12 + 7, "river"
        assert abs(y - 100) > 2 + 7, "ditch"
        assert zone.point_in_polygon(*s, FIELD) and not g.in_water(*s)
    assert any(abs(xy(s)[0] + 50) < 1 for s in seen) and any(abs(xy(s)[1] + 50) < 1 for s in seen), "spread over both"


def test_bridges_crossings_tunnels_busy_roads_rails_and_private_ground_are_left_out():
    bad = [way([(-300, 0), (300, 0)], highway="footway", bridge="yes"),
           way([(-300, 20), (300, 20)], highway="path", tunnel="yes"),
           way([(-300, 40), (300, 40)], highway="footway", footway="crossing"),
           way([(-300, 60), (300, 60)], highway="service", access="private"),
           way([(-300, 80), (300, 80)], highway="service", service="driveway"),
           way([(-300, 120), (300, 120)], highway="track", foot="no"),
           way([(-300, 205), (300, 205)], highway="footway"),                   # right next to a busy road
           way([(-300, 200), (300, 200)], highway="secondary"),
           way([(-300, -205), (300, -205)], highway="footway"),                 # right next to a railway
           way([(-300, -200), (300, -200)], railway="rail")]
    good = way([(-300, -100), (300, -100)], highway="track", access="private", foot="permissive")
    for s in spots(make(bad + [good])):
        assert abs(xy(s)[1] + 100) < 1


def test_a_lake_made_of_pieces_with_an_island():
    outer = [square(0, 0, 200)[:3], square(0, 0, 200)[2:]]
    lake = {"type": "relation", "tags": {"type": "multipolygon", "natural": "water"}, "members":
            [{"type": "way", "role": "outer", "geometry": [ll(*p) for p in part]} for part in outer] +
            [{"type": "way", "role": "inner", "geometry": [ll(*p) for p in square(0, 0, 60)]}]}
    g = make([lake, FOOTPATH])
    assert g.in_water(LAT + 100 / zone.M_LAT, LON) and not g.in_water(LAT, LON)
    for s in spots(g):
        x, y = xy(s)
        assert abs(x) > 200 + 7 or (abs(x) < 60 - 7 and abs(y) < 60 - 7)


def test_an_open_field_without_paths_uses_any_dry_ground():
    g = make([POND, DITCH, way([(0, 0), (30, 0)], highway="footway")])
    seen = spots(g)
    assert all(not g.in_water(*s) and zone.point_in_polygon(*s, FIELD) for s in seen)
    assert len({(round(xy(s)[0] / 100), round(xy(s)[1] / 100)) for s in seen}) > 20, "spread over the whole field"


def test_forbidden_areas_a_smaller_field_and_a_ring_around_a_spot():
    g = make([FOOTPATH, STREET])
    small = zone.regular_polygon(LAT, LON, 150, 24)
    forbidden = [{"type": "circle", "lat": LAT - 50 / zone.M_LAT, "lng": LON, "radius": 40},
                 {"type": "line", "width": 20, "points": [{"lat": LAT + 60 / zone.M_LAT, "lng": LON + d / KX} for d in (-200, 200)]}]
    rng = random.Random(3)
    for _ in range(200):
        s = g.spot(small, forbidden, rng=rng)
        x, y = xy(s)
        assert zone.point_in_polygon(*s, small)
        assert (x * x + (y + 50) ** 2) ** .5 > 40 and abs(y - 60) > 10
        r = g.spot(FIELD, near=(LAT, LON), min_m=100, max_m=250, rng=rng)
        assert 99 <= haversine(LAT, LON, *r) <= 251


def test_no_safe_ground_gives_none_and_a_broken_download_raises():
    g = make([way(square(0, 0, 3000), natural="water"), FOOTPATH])
    assert g.spot(FIELD) is None

    class Down:
        def raise_for_status(self):
            raise OSError("504")
    down = lambda *a, **k: Down()
    with pytest.raises(RuntimeError, match="504.*504"):
        ground.load((51.97, 5.73, 51.98, 5.75), "http://tiles.test", "http://overpass.test", http_get=down, http_post=down)


def test_overpass_gets_its_own_query_and_the_disk_cache(tmp_path):
    calls = []

    def no_tiles(*a, **kw):
        raise OSError("no tiles today")

    class Answer:
        def raise_for_status(self): pass
        def json(self): return {"elements": [FOOTPATH, STREET, POND]}

    def post(url, data, **kw):
        calls.append(data["data"])
        return Answer()
    bbox = bbox_of([(LAT, LON)], margin_m=450)
    for _ in range(2):
        g = ground.load(bbox, "http://tiles.test", "http://overpass.test", str(tmp_path), http_get=no_tiles, http_post=post)
        assert g.spot(FIELD) and g.in_water(LAT, LON + 150 / KX)
    assert len(calls) == 1 and 'way["highway"]' in calls[0] and "ditch" in calls[0] and "building" not in calls[0]
