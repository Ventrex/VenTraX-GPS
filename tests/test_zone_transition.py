import random
import zone

LAT, LNG = 52.1, 5.38
CFG = dict(headstart_sec=0, first_sec=120, interval_sec=120, warning_sec=60,
           factor=.8, min_radius_m=50, transition_min_sec=180, duration_sec=3600)

def test_overdue_never_shrinks_on_warning_tick():
    pts = zone.regular_polygon(LAT,LNG,600)
    state, events = zone.step({}, 500, CFG, pts, random.Random(42), players=[])
    assert [e[0] for e in events] == ['warn']
    assert state['pending']['at'] >= 680
    state['last_tick']=679  # normal ticks continued through the warning
    state, events = zone.step(state, 680, CFG, pts, random.Random(42), players=[])
    assert [e[0] for e in events] == ['shrink']
    assert state['last_transition']['previous_points'] == pts
    assert zone.step(state, 681, CFG, events[0][1]['points'], players=[])[1] == []

def test_walking_allowance_includes_slowest_player():
    pts = zone.regular_polygon(LAT,LNG,1500)
    target = zone.regular_polygon(LAT,LNG,200)
    player = {'lat': LAT+.01, 'lng': LNG}
    assert zone.travel_seconds(pts, target, [], [player]) > 1000

def test_forbidden_railway_cannot_be_crossed():
    pts = zone.regular_polygon(LAT,LNG,600)
    target = zone.regular_polygon(LAT,LNG+.004,100)
    rail = {'type':'line','width':20,'points':[{'lat':LAT-.01,'lng':LNG},{'lat':LAT+.01,'lng':LNG}]}
    assert zone.travel_seconds(pts,target,[rail],[{'lat':LAT,'lng':LNG-.003}]) is None


def test_outage_reannounces_overdue_pending_instead_of_shrinking():
    pts=zone.regular_polygon(LAT,LNG,600)
    state,events=zone.step({},500,CFG,pts,random.Random(42),players=[])
    assert events[0][0]=='warn'
    proposed=state['pending']['points']
    resumed,events=zone.step(state,700,CFG,pts,players=[])
    assert [e[0] for e in events]==['warn']
    assert resumed['pending']['points']==proposed
    assert resumed['pending']['at']>=880 and resumed['pending']['revision']==1
