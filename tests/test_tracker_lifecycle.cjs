const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
let permission='prompt', watches=0, reads=0, cleared=0,wakes=0,fixes=0, clock=Date.now();
let watcherCallback, watcherError, status, watchOptions;
const storage=new Map(), persistent=new Map();
const storageApi=m=>({getItem:k=>m.get(k),setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)});
const root={
  sessionStorage:storageApi(storage),localStorage:storageApi(persistent),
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
const create=(sessionKey,lobby=false)=>root.VXTracking.createTracker({sessionKey,lobby,onFix:()=>fixes++,onStatus:s=>status=s,onWake(){}});
(async()=>{
  assert.equal(await root.VXTracking.shouldStartLobby('a'),false,'new lobby asks once');
  const lobby=create('a',true);
  lobby.start();await tick();assert.equal(watches,0);assert.equal(status,'consent');
  lobby.start(true);await tick();lobby.start(true);lobby.resume();await lobby.refresh();
  assert.equal(watches,1,'lobby approval uses exactly one watch');
  assert.equal(reads,0,'no concurrent reads before first fix');
  // Safari still reports prompt despite giving a real position.
  watcherCallback(fix());await tick();
  assert.ok(fixes&&wakes);assert.equal(status,'active');
  assert.equal(await root.VXTracking.shouldStartLobby('future-game'),true);
  await lobby.refresh();assert.equal(reads,0,'ambiguous permission uses existing watch without another request');
  const before = {fixes,cleared};
  let gameFixes=0;
  assert.throws(()=>lobby.handoff({sessionKey:'other'}),/mismatch/);
  const dashboard=lobby.handoff({sessionKey:'a',onFix:()=>gameFixes++});
  dashboard.start();dashboard.resume();await tick();
  watcherCallback(fix());
  assert.equal(gameFixes,2,'game receives current position and next update');
  assert.deepEqual({fixes,cleared},before,'no lobby callback or clearWatch');
  assert.equal(watches,1);assert.equal(reads,0);
  dashboard.stop();
  // Same game after a page reload, new tracker, permission still prompt.
  const game=create('a');game.start();await tick();game.resume();game.start();
  assert.equal(watches,2,'game starts actual location API despite prompt');
  watcherCallback(fix());assert.equal(status,'active');
  permission='denied';await game.refresh();assert.equal(status,'active','misleading query cannot defeat a real watch');
  document.visibilityState='hidden';const count=reads;
  game.resume();await game.refresh();assert.equal(reads,count);
  document.visibilityState='visible';permission='granted';game.resume();await tick();assert.ok(reads>count);
  game.stop();
  // No session markers in a new tab; the prior activation is for the site, not a game.
  storage.clear();permission='unknown';
  const nextLobby=create('b',true);nextLobby.start();await tick();assert.equal(watches,3);
  watcherCallback(fix());nextLobby.stop();
  const nextGame=create('b');nextGame.start();await tick();assert.equal(watches,4);
  watcherError({code:3});nextGame.start(true);await tick();
  assert.equal(watchOptions.enableHighAccuracy,false,'timeout switches to network location');assert.equal(watches,5);
  watcherCallback(fix());
  watcherError({code:1});assert.equal(status,'permission');
  nextGame.resume();await nextGame.refresh();await tick();assert.equal(watches,5,'real denial does not loop');
  assert.equal(root.VXTracking.previouslyActivated('b'),false,'real denial invalidates preference');
  nextGame.start(true);await tick();assert.equal(watches,6);watcherCallback(fix());assert.equal(status,'active');nextGame.stop();
  // Even an ambiguous/denied API query on an already joined game cannot stop the actual geolocation call.
  persistent.clear();storage.clear();permission='denied';
  const reload=create('c');reload.start();await tick();assert.equal(watches,6);assert.equal(status,'consent');reload.start(true);await tick();assert.equal(watches,7);watcherCallback(fix());assert.equal(status,'active');
  reload.stop();
})().catch(err=>{console.error(err);process.exit(1)});
