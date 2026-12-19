"""Reproducible, original procedural winter sound effects; no samples or copyrighted melodies.
Requires Python 3 and FFmpeg. Generates compact mono MP3 assets under static/sfx/christmas.
"""
import math
import random
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path

RATE=24000
OUT=Path(__file__).resolve().parents[1]/'static/sfx/christmas'
OUT.mkdir(parents=True,exist_ok=True)
rng=random.Random(20261219)
def sound(event, notes, mode='bells', duration=2.4):
    data=[0.0]*int(RATE*duration)
    def add(at,dur,fn):
        for i in range(min(int(dur*RATE),len(data)-int(at*RATE))):
            data[int(at*RATE)+i]+=fn(i/RATE)
    def note(at,f,vol=.14):
        # Inharmonic overtones emulate the resonances of a small metal bell.
        add(at,1.3,lambda t:vol*min(1,t*900)*(
            math.sin(2*math.pi*f*t)*math.exp(-t*3.2)+
            .42*math.sin(2*math.pi*f*2.39*t)*math.exp(-t*5.2)+
            .21*math.sin(2*math.pi*f*4.08*t)*math.exp(-t*10)+
            .10*math.sin(2*math.pi*f*6.2*t)*math.exp(-t*18)))
    def texture(at,dur,vol,kind):
        low=0
        def f(t):
            nonlocal low
            x=rng.uniform(-1,1);low=.92*low+.08*x
            env=(math.sin(math.pi*t/dur)**.7)
            if kind=='wind':return vol*env*(low*1.6+.1*x)*(1+.2*math.sin(2*math.pi*5*t))
            if kind=='snow':return vol*env*(.65*x+.35*low)*math.exp(-t*5)
            return vol*env*(x-low)*(.6+.4*math.sin(t*84)**2)
        add(at,dur,f)
    if mode=='sleigh':
        for i in range(7):
            texture(.08+i*.13,.09,.16,'metal')
            note(.08+i*.13,1120+rng.randint(-130,130),.038)
    elif mode=='wind':
        texture(0,duration-.1,.22,'wind')
        for t in (.25,.9,1.6):texture(t,.35,.18,'snow')
    elif mode=='snow':
        texture(0,.35,.26,'wind');texture(.23,.32,.5,'snow')
    elif mode=='urgent':
        for i in range(4):
            at=i*.29
            add(at,.23,lambda t: .2*math.sin(2*math.pi*(720*t+250*t*t))*min(1,t*90)*math.exp(-2*t))
            note(at,392 if i%2 else 523,.14)
    elif mode=='gift':
        texture(0,.35,.22,'snow')
        for k in range(5):note(.2+k*.08,1047+k*90,.055)
    elif mode=='ice':
        for k in range(9):texture(k*.07,.10,.14,'metal')
    for i,f in enumerate(notes):note(i*.20+.08,f,.17 if mode!='wind' else .065)
    peak=max(abs(x) for x in data) or 1
    samples=array('h',(round(max(-1,min(1,x/max(peak,0.65)*.78))*32767) for x in data))
    with tempfile.TemporaryDirectory() as tmp:
        wav=Path(tmp)/'effect.wav'
        with wave.open(str(wav),'wb') as out:
            out.setnchannels(1);out.setsampwidth(2);out.setframerate(RATE);out.writeframes(samples.tobytes())
        subprocess.run(['ffmpeg','-y','-loglevel','error','-i',str(wav),'-codec:a','libmp3lame','-b:a','48k',str(OUT/(event+'.mp3'))],check=True)
FX={
 'intro':([392,494,659,784,587,659,494,784,988,659],'sleigh',4.3),
 'countdown_tick':([880],'bells',.6),'go':([523,659,880,1047],'sleigh',2.4),
 'end':([784,659,494,392],'bells',2.4),'end_win':([523,659,784,988,1047],'sleigh',3.3),
 'end_lose':([523,440,349,262],'wind',2.8),
 'ambient':([659,784,587],'wind',4.3),
 'hunter_near':([392,523,392],'sleigh',1.8),'hunter_close':([523,659,523,659],'urgent',1.8),
 'zone_out':([], 'urgent',1.8),'zone_back':([523,784,1047],'bells',1.8),
 'zone_shrink':([1047,784,523,392],'urgent',2.2),'gps_lost':([784,392,262],'urgent',1.8),
 'snowball_hit':([784,1047],'snow',1.35),'snowball_miss':([440],'snow',.9),
 'life_hit':([392,262],'urgent',1.2),'caught':([523,330,262],'ice',1.9),
 'mission_new':([440,659,880],'bells',1.9),'mission_done':([523,659,880,1047],'gift',2.3),
 'lootbox_open':([587,784,988,1175],'gift',2.3),'power':([659,784,1175],'ice',1.7),
 'freeze':([1319,1047,880],'ice',1.7),'item':([659,880],'gift',1.6),
 'shelter':([392,523,659],'wind',2.0),'target_start':([392,523,392,659],'urgent',2.1),
 'target_end':([523,659],'bells',1.4),'location_reveal':([784,988,784],'bells',1.6),
 'tracked':([587,784,587],'ice',1.5),'mission_fail':([523,349,262],'wind',1.6),
 'offline_start':([659,440],'wind',1.6),'offline_end':([440,659,880],'bells',1.6),
 'badge':([523,659,784,1047],'sleigh',2.1),'chat':([784,988],'bells',1.0),
 'photo':([784,1047],'gift',1.1),'pause':([523,392],'bells',1.1),
 'resume':([392,523,659],'bells',1.4),'speed_warning':([523,392],'urgent',1.3),
 'hazard':([392,349],'ice',1.4),'emergency':([], 'urgent',2.5),
 'player_left':([523,392,349],'bells',1.6)
}
if __name__=='__main__':
    for event,(notes,mode,duration) in FX.items():sound(event,notes,mode,duration)
