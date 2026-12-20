const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
let permission='prompt', watches=0, reads=0, cleared=0,wakes=0,fixes=0, clock=Date.now();
let watcherCallback, watcherError, status, watchOptions;
const storage=new Map();
const root={
  sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
  navigator:{
    permissions:{query: async()=>{if(permission==='unknown')throw Error('not supported');return {state:permission};}},
    geolocation:{
      watchPosition:(ok,err,options)=>{watcherCallback=ok;watcherError=err;watchOptions=options;return ++watches;},
      clearWatch:()=>{cleared++;},
      getCurrentPosition:(ok)=>{reads++;ok(fix());}
    },
    wakeLock:{request:async()=>{wakes++;return {addEventListener(){},release:async()=>{}};}}
  },
  screen:{orientation:{angle:0}}, addEventListener(){}, removeEventListener(){}
};
function fix(){clock+=100;return {timestamp:clock,coords:{latitude:52.1,longitude:5.38,accuracy:5}};}
const document={visibilityState:'visible',addEventListener(){},removeEventListener(){}};
vm.runInNewContext(fs.readFileSync('static/js/vxtracking.js','utf8'),{
  window:root, document, Date, Number, Math, Promise,
  setInterval:()=>1, clearInterval:()=>{}
});
const tick=()=>new Promise(r=>setImmediate(r));
const create=(sessionKey)=>root.VXTracking.createTracker({sessionKey,onFix:()=>fixes++,onStatus:s=>status=s,onWake(){}});
(async()=>{
  const tracker=create('a');
  tracker.start();await tick();
  assert.equal(watches,0,'active play must not prompt automatically');
  assert.equal(status,'permission');
  tracker.start(true);await tick();tracker.start(true);tracker.resume();await tracker.refresh();
  assert.equal(watches,1,'deliberate retry uses exactly one watch');
  assert.equal(reads,0,'no concurrent getCurrentPosition before first fix');
  permission='granted';watcherCallback(fix());await tick();
  assert.ok(fixes&&wakes);assert.equal(status,'active');
  await tracker.refresh();assert.equal(reads,1);
  document.visibilityState='hidden';const count=reads;
  tracker.resume();await tracker.refresh();assert.equal(reads,count);
  document.visibilityState='visible';tracker.resume();await tick();assert.ok(reads>count);
  tracker.stop();
  permission='unknown';const game=create('a');game.start();await tick();
  assert.equal(watches,2,'Safari missing Permissions API can resume a recently verified game');
  watcherCallback(fix());assert.equal(status,'active');
  permission='prompt';await game.refresh();assert.equal(status,'active','ambiguous permission cannot kill live watch');
  watcherError({code:3});game.start(true);await tick();assert.equal(watchOptions.enableHighAccuracy,false,'timeout switches to network location');
  watcherCallback(fix());
  watcherError({code:1});assert.equal(status,'permission');assert.ok(cleared>=2);
  assert.equal(root.VXTracking.recentlyVerified('a'),false,'denial invalidates previous verification');
  game.stop();
  const other=create('b');permission='unknown';other.start();await tick();assert.equal(watches,3,'unknown permission without a fix does not prompt');
  other.stop();
})().catch(err=>{console.error(err);process.exit(1)});
