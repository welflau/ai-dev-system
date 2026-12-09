import json,hashlib,subprocess,urllib.request as u
from pathlib import Path
from playwright.sync_api import sync_playwright
import argparse
args = argparse.ArgumentParser(description="黑盒复测 ADS 工单交付的云海飞行队（不修改游戏目录）")
args.add_argument("--repo", type=Path, required=True)
args.add_argument("--url", required=True, help="ADS 开发预览根 URL")
args.add_argument("--commit", required=True)
options = args.parse_args()
repo, url, commit = options.repo.resolve(), options.url.rstrip("/") + "/", options.commit
files=['index.html','src/game.js','game.js','game.json','project.config.json','README.md','test/acceptance.test.js']
def blob(f):return subprocess.check_output(['git','-C',str(repo),'show',commit+':'+f]).decode('utf8')
source={f:blob(f) for f in files}
print('source_set',hashlib.sha256(json.dumps(source,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),flush=True)
for f in files: assert u.urlopen(url+f).read().decode('utf8').replace('\r\n','\n')==source[f].replace('\r\n','\n'),f
js="""let queue=[],t=0,seed=237;window.requestAnimationFrame=fn=>queue.push(fn);window.stepFrames=(n)=>{for(let i=0;i<n;i++){t+=1000/60;let pending=queue.splice(0);pending.forEach(cb=>cb(t));}};Math.random=()=>((seed=(Math.imul(seed,1664525)+1013904223)>>>0)/4294967296);"""
with sync_playwright() as w:
 b=w.chromium.launch(headless=True);ctx=b.new_context(viewport={'width':360,'height':640},has_touch=True)
 p=ctx.new_page();errors=[];bad=[];p.on('pageerror',lambda e:errors.append(str(e)));p.on('response',lambda r:bad.append((r.status,r.url)) if r.status>=400 else None)
 p.add_init_script(js);p.goto(url+'index.html'); st=lambda e:p.evaluate('() => window.__game.'+e)
 step=lambda n:p.evaluate('(n)=>stepFrames(n)',n)
 assert st('state')=='ready';p.keyboard.press('Enter');start=st('player.x');p.keyboard.down('a');step(13);p.keyboard.up('a');assert st('player.x')<start-25
 cdp=ctx.new_cdp_session(p)
 for kind,x,y in [('touchStart',112,390),('touchMove',223,490)]:
  cdp.send('Input.dispatchTouchEvent',{'type':kind,'touchPoints':[{'x':x,'y':y}]});step(30)
 cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]});assert abs(st('player.x')-223)<1
 p.keyboard.press('p');assert st('state')=='paused';elapsed=st('elapsed');step(180);assert st('elapsed')==elapsed;p.keyboard.press('p');assert st('state')=='playing'
 bestElapsed=0;minInterval=10;scoreSeen=0;death=False
 for i in range(150):
  if st('state')=='gameover':break
  step(240);bestElapsed=st('elapsed');minInterval=min(minInterval,st('spawnInterval'));scoreSeen=max(scoreSeen,st('score'))
 assert st('state')=='gameover' and st('lives')==0,(st('state'),st('lives'),scoreSeen,bestElapsed)
 assert scoreSeen>0 and st('highScore')==scoreSeen and minInterval<1.27,(scoreSeen,minInterval)
 print('H5: keyboard/touch/pause/gameover passed; score, lives, virtual seconds, minimum spawn interval:',scoreSeen,st('lives'),round(bestElapsed,2),minInterval,flush=True)
 p.keyboard.press('Space');assert st('state')=='playing' and st('lives')==3 and st('score')==0;p.reload();assert st('highScore')==scoreSeen
 p.goto((repo/'index.html').as_uri());assert st('state')=='ready';p.keyboard.press('Enter');step(150);assert st('bullets.length')>0
 print('H5: restart, persistent score, file:// start, no page errors:',errors,'HTTP errors:',bad,flush=True);assert not errors and not bad
 page=ctx.new_page();page.goto('about:blank')
 # Web Worker has a real 2D renderer but no document/window. Only platform APIs are simulated.
 wx_result=page.evaluate("""async ([clock,core,entry])=>{
   const boot=clock.replaceAll('window.','self.')+
     ';self.module={exports:{}};self.GameGlobal={};let created=0,first=null;'+
     'self.wx={createCanvas:()=>{let c=new OffscreenCanvas(360,640);if(!created++)first=c;return c;},getSystemInfoSync:()=>({windowWidth:360,windowHeight:640,pixelRatio:1}),onTouchStart:fn=>self.down=fn,onTouchMove:fn=>self.move=fn,onTouchEnd:fn=>self.up=fn,getStorageSync:()=>0,setStorageSync:()=>{}};';
   const check=';let g=GameGlobal.__game;let ready=g.state;down({touches:[{clientX:180,clientY:480}]});down({touches:[{clientX:178,clientY:460}]});move({touches:[{clientX:92,clientY:220}]});stepFrames(160);up();postMessage([ready,g.state,g.player.x,g.bullets.length,g.canvas===first,typeof document]);';
   const body=boot+core+';self.require=(id)=>{if(id!=="./src/game.js")throw Error(id);return module.exports;};'+entry+check;
   const url=URL.createObjectURL(new Blob([body],{type:'text/javascript'}));
   const worker=new Worker(url);
   try{return await new Promise((resolve,reject)=>{worker.onmessage=e=>resolve(e.data);worker.onerror=e=>reject(Error(e.message));});}
   finally{worker.terminate();URL.revokeObjectURL(url)}
 }""",[js,source['src/game.js'],source['game.js']])
 ready,playing,x,shots,primary,doc=wx_result
 assert (ready,playing,primary,doc)==('ready','playing',True,'undefined') and abs(x-92)<1 and shots>0,wx_result
 print('wx API simulation (no DOM): first canvas, shared module, drag and autofire passed',flush=True);b.close()
