/** Run: node --experimental-strip-types scripts/tests/verify_webracing_finish.mjs <repo>
 * Drive the production physics with ordinary controls. The visible gantry is track[0].
 * Finishing at a fixed odometer reading can pass a centre-line run and fail both lanes.
 */
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
const { track, TRACK_HALF_WIDTH, createRace, startRace, stepRace } =
  await import(pathToFileURL(resolve(process.argv[2], 'race/physics.ts')).href);
const n = track.length, dt = 1/60;
function tangent(i) {
  const a=track[(i+n-1)%n], b=track[(i+1)%n];
  const dx=b.x-a.x, dz=b.z-a.z, len=Math.hypot(dx,dz);
  return {x:dx/len, z:dz/len};
}
function crossesPaint(from,to) {
  const p=track[0], t=tangent(0);
  const side=q=>(q.x-p.x)*t.x+(q.z-p.z)*t.z;
  const a=side(from), b=side(to);
  // The rendered checker strip is 1.4 world units deep (buildGantry).
  // At 60 Hz a legitimate finish can occur inside the strip just before its midline.
  if (!(a <= .7 && b >= -.7 && b > a)) return false;
  const f=Math.max(0,Math.min(1,-a/(b-a)));
  return Math.hypot(from.x+f*(to.x-from.x)-p.x,from.z+f*(to.z-from.z)-p.z) <= TRACK_HALF_WIDTH+.5;
}
let failed = false;
for (const offset of [0, 3, -3]) {
  const lane=track.map((p,i)=>{const t=tangent(i); return {x:p.x-offset*t.z,z:p.z+offset*t.x};});
  const race=createRace(); startRace(race);
  let atLine=false, distance=NaN;
  for (let frame=0;frame<12000 && race.state==='racing';frame++) {
    const {x,z,heading,speed}=race.car;
    const dist=p=>Math.hypot(x-p.x,z-p.z);
    const i=lane.reduce((best,p,j)=>dist(p)<dist(lane[best])?j:best,0);
    const aim=lane[(i+2)%n], angle=Math.atan2(aim.x-x,aim.z-z)-heading;
    const error=Math.atan2(Math.sin(angle),Math.cos(angle));
    stepRace(race,{throttle:speed<12?1:0,brake:0,steer:Math.min(1,Math.max(-1,2.3*error))},dt);
    if (race.state==='finished') {
      atLine=crossesPaint({x,z},race.car);
      distance=Math.hypot(race.car.x-track[0].x,race.car.z-track[0].z);
    }
  }
  console.log(`lane offset ${offset}: ${race.state}, finish on painted strip=${atLine}, distance to centre=${distance.toFixed(2)}`);
  failed ||= !atLine;
}
assert.ok(!failed, 'All three lanes must finish on the frame that crosses the visible line forwards');
