const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
let permission='prompt', watches=0, reads=0, cleared=0,wakes=0,fixes=0, clock=Date.now();
let watcherCallback, currentWatch;
const root={
  navigator:{
    permissions:{query: async()=>({state:permission})},
    geolocation:{
      watchPosition:(ok)=>{watcherCallback=ok;currentWatch=++watches;return currentWatch;},
      clearWatch:()=>{cleared++;},
      getCurrentPosition:(ok)=>{reads++;clock+=100;ok({timestamp:clock,coords:{latitude:52.1,longitude:5.38,accuracy:5}});}
    },
    wakeLock:{request:async()=>{wakes++;return {addEventListener(){},release:async()=>{}};}}
  },
  screen:{orientation:{angle:0}}, addEventListener(){}, removeEventListener(){}
};
const document={visibilityState:'visible',addEventListener(){},removeEventListener(){}};
vm.runInNewContext(fs.readFileSync('static/js/vxtracking.js','utf8'),{
  window:root, document, Date, Number, Math, Promise,
  setInterval:()=>1, clearInterval:()=>{}
});
const tick=()=>new Promise(r=>setImmediate(r));
(async()=>{
  const tracker=root.VXTracking.createTracker({onFix:()=>fixes++,onStatus(){},onWake(){}});
  tracker.start();await tick();
  assert.equal(watches,0,'active play must not prompt when permission is prompt');
  assert.equal(reads,0);
  permission='granted';tracker.resume();await tick();await tick();
  assert.equal(watches,1);assert.ok(reads>=1&&wakes>=1&&fixes>=1);
  document.visibilityState='hidden';const count=reads;
  tracker.resume();await tracker.refresh();assert.equal(reads,count);
  document.visibilityState='visible';tracker.resume();await tick();
  assert.ok(reads>count,'unlock must request a new fix');
  const before=reads;permission='denied';await tracker.refresh();
  assert.equal(reads,before,'revoked permission cannot trigger a new question');
  tracker.stop();assert.ok(cleared>=1);
})().catch(err=>{console.error(err);process.exit(1)});
