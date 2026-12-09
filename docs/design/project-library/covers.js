// Original vector cover studies for this offline mockup. No project assets are loaded.
(() => {
  const paths = {
    bolt:'M13 2 4 14h7l-1 8 10-13h-7z', grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z', folder:'M3 7h6l2 2h10v10H3z M3 7V5h7l2 2',
    pulse:'M2 13h5l3-7 4 13 3-6h5', layers:'m3 8 9-5 9 5-9 5z M3 12l9 5 9-5 M3 16l9 5 9-5', dots:'M5 12h.01 M12 12h.01 M19 12h.01',
    chat:'M4 4h16v12h-8l-5 4v-4H4z M8 9h8', gear:'M12 3l2 2 3-1 1 3 3 1-1 3 1 3-3 1-1 3-3-1-2 2-2-2-3 1-1-3-3-1 1-3-1-3 3-1 1-3 3 1z M15 11a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    plus:'M12 4v16 M4 12h16', import:'M12 3v12 m-5-5 5 5 5-5 M4 15v5h16v-5', search:'M16.5 16.5l4.5 4.5 M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0',
    sort:'M4 6h15 M4 12h10 M4 18h5', arrow:'M6 18 18 6 M7 6h11v11', chevron:'m9 5 7 7-7 7', globe:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 12h18 M12 3c5 6 5 12 0 18-5-6-5-12 0-18',
    stack:'m3 8 9-5 9 5-9 5z M3 13l9 5 9-5', terminal:'m4 6 6 6-6 6 M13 18h7', close:'m5 5 14 14 M19 5 5 19', cabinet:'M4 4h16v16H4z M4 10h16 M10 7h4 M10 14h4'
  };
  window.ico=(key,size=18)=>'<svg aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(key==='dots'?3:1.7)+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[key]+'"/></svg>';
  const tag=(d,fill,extra='')=>'<path d="'+d+'" fill="'+fill+'" '+extra+'/>';
  const line=(d,col,w=1,extra='')=>tag(d,'none','stroke="'+col+'" stroke-width="'+w+'" '+extra);
  const rect=(x,y,w,h,c)=>'<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" fill="'+c+'"/>';
  const circle=(x,y,r,c)=>'<circle cx="'+x+'" cy="'+y+'" r="'+r+'" fill="'+c+'"/>';
  const rep=(n,f)=>Array.from({length:n},(_,i)=>f(i)).join('');
  const iso=(x,y,s,h,a,b,c)=>tag('M'+x+' '+y+'l'+s+' '+(-s/2)+' '+s+' '+s/2+' -'+s+' '+s/2+'z',a)+tag('M'+x+' '+y+'l'+s+' '+s/2+'v'+h+'l-'+s+' -'+s/2+'z',b)+tag('M'+(x+s)+' '+(y+s/2)+'l'+s+' -'+s/2+'v'+h+'l-'+s+' '+s/2+'z',c);
  const gfx = {
    race:()=> {
      const route='M-30 137L84 87q24-11 49 0l54 24q21 9 43-5l66-42q15-10 3-16l-40-19q-12-6-33 4l-46 23q-19 9-38 0L69 23Q44 12 7 27l-29 12';
      return rect(0,0,400,150,'#b1c981')+rep(17,i=>line('M'+(i*34-95)+' 0l-65 150','#97b477',.7))+circle(350,155,71,'#c9d99a')+line(route,'#ebebbe',24,'stroke-linecap="round"')+line(route,'#303e35',18,'stroke-linecap="round"')+line(route,'#c4c9a3',1.1,'stroke-dasharray="5 5"')+
      '<g transform="translate(199 111) rotate(-10)"><rect x="-8" y="-5" width="16" height="10" rx="2" fill="#ef643d"/><path d="M-3-4h6v8h-6z" fill="#512e26"/><path d="M-9-5v10m18-10v10" stroke="#eb3e20" stroke-width="3"/></g>'+
      rep(14,i=>rect(325+i%7*5,18+Math.floor(i/7)*5,5,5,(i%7+Math.floor(i/7))%2?'#384438':'#dae4ab'));
    },
    tomb:()=>rect(0,0,400,150,'#e0aa72')+circle(272,44,27,'#f3d49a')+tag('M0 99 73 51l39 19 51-42 88 64 61-36 88 37v57H0z','#c88e62')+tag('M0 117 77 75l48 14 47-35 89 51 67-30 72 31v44H0z','#b47754')+
      tag('M130 115l14-13h12V90h14V77h13V64h14V48h35v16h15v13h13v13h13v12h12l15 13z','#814e3d')+tag('M214 48h18v16h15v13h13v13h13v12h12l15 13h-86z','#684338')+rect(206,48,20,17,'#70483a')+
      rep(7,i=>line('M'+(212-i*5)+' '+(67+i*7)+'h'+(6+i*10),'#edb477',1.5))+tag('M0 138l59-30 55 8 70 12 56-9 70 5 90-41v67H0z','#4f4236')+
      tag('M0 0h51l-9 15-13 5 2 13-14 8-4 29L0 82z M400 0h-30l7 21 11 13-3 22 15 18z','#79503c'),
    ridge:()=>rect(0,0,400,150,'#94aaca')+circle(276,45,24,'#e0d8bd')+tag('M0 114l69-48 43 19 52-38 41 24 39-36 61 44 38-18 57 39v51H0z','#798dae')+
      tag('M-6 118 68 73l49 14 51-50 24 21 23-12 55 48 44-20 92 43v33H0z','#495d83')+tag('m114 88 54-51 24 21-24-7-5 10-12-1-14 20z','#d0d3d4')+
      tag('M0 148l79-31 34-15 42 10 51-26 44 22 32-13 62 20 56-14v49H0z','#293e5d')+rep(9,i=>line('M-15 '+(151+i*6)+' Q91 '+(107+i*3)+' 138 '+(120+i*4)+' T211 '+(102+i*5)+' T310 '+(108+i*5)+' T421 '+(91+i*6),'#7c94ac',.8))+
      line('M50 95l-7-20m-3 0h7 M334 39h13m-6-6v12','#d4dbdf',1),
    pixel:()=>rect(0,0,400,150,'#b7a4df')+circle(270,43,24,'#e5cef1')+rep(17,i=>rect((i*61+30)%400,(i*31+13)%95,2,2,'#efe8ff'))+
      tag('M0 95h24V76h30v14h20V62h29v16h40v-9h26V54h33v15h40v21h30V61h30V48h30v23h37v-7h31v88H0z','#a18bc7')+
      iso(69,116,53,22,'#eee0ff','#7563a0','#594d83')+iso(163,80,38,19,'#e9dcfc','#7e6ca7','#65558b')+iso(245,104,60,27,'#ded0f4','#746295','#51466d')+
      rect(192,49,12,5,'#302b48')+rect(188,54,19,10,'#372e50')+rect(188,64,6,5,'#372e50')+rect(201,64,6,5,'#372e50')+rect(201,56,4,3,'#f7e5ba')+rep(3,i=>iso(225+i*17,54-i*6,4,3,'#ffe3a3','#dfb26f','#a08366')),
    pack:()=>rect(0,0,400,150,'#7ca7a3')+rep(14,i=>line('M-20 '+(13*i)+'Q100 '+(-25+11*i)+' 220 '+(47+8*i)+'T420 '+(11+11*i),'#a8c3b5',1))+
      '<g transform="translate(196 72) rotate(-12)">'+line('M-17-28v-12q0-12 15-12t16 12v12','#2c4c4e',6)+tag('M-28-31h47l13 13 4 52-8 8h-53l-9-12 2-48z','#29494b')+tag('m-28-31 47 0 6 10-3 37h-49l-1-37z','#adc7b5')+rect(-22,4,40,24,'#648f87')+line('M-18 8h32','#c6d4bd',2)+rect(-11,-29,5,26,'#486e6c')+rect(9,-29,5,26,'#486e6c')+'</g>',
    comic:()=>rect(0,0,400,150,'#c88f99')+'<g transform="translate(204 80) rotate(-12)">'+rect(-110,-42,71,87,'#4c3c4a')+rect(-105,-37,61,77,'#dea7a4')+rep(7,i=>line('M-103 '+(i*9-36)+'l55 -12','#7d5866',1.5))+rect(-40,-51,75,97,'#453845')+rect(-35,-46,65,87,'#f0c6b8')+tag('m0-29 4 17 15-5-8 14 13 7-17 1 2 16-10-12-10 13 3-17-15 2 11-11-12-8 15 1z','#ac6674')+rect(36,-38,66,84,'#57424e')+rect(41,-33,56,74,'#d09ba1')+circle(70,-6,14,'#edc5b7')+tag('m42 39 23-28 10 11 12-16 11 33z','#765566')+'</g>',
    rig:()=>rect(0,0,400,150,'#a3bdb3')+rep(13,i=>line('M'+(i*32-30)+' 0v150','#8da9a2',.65))+rep(7,i=>line('M0 '+i*25+'h400','#8da9a2',.65))+
      '<g fill="none" stroke="#395b58" stroke-width="1.4">'+rep(12,i=>'<ellipse cx="'+(136+i*11)+'" cy="'+(86-21*Math.sin(i*.47))+'" rx="'+(18+i%4*2)+'" ry="'+(33+9*Math.cos(i*.55))+'" transform="rotate('+(-18+i*4)+' '+(136+i*11)+' '+(86-21*Math.sin(i*.47))+')"/>')+'</g>',
    none:()=>rect(0,0,400,150,'#31343c')+rep(11,i=>line('M'+(i*44-140)+' 0l-80 150','#444751',.85))+line('M171 88V59l29-17 29 17v30l-29 17z M171 59l29 17 29-17 M200 76v30','#9396a5',1.6)
  };
  window.cover=(kind,idx)=>{const id='dots'+idx;return '<svg class="art" viewBox="0 0 400 150" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><defs><pattern id="'+id+'" width="4" height="4" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".68" fill="#19252b" opacity=".15"/></pattern></defs>'+gfx[kind]()+'<rect width="400" height="150" fill="url(#'+id+')" opacity=".57"/></svg>';};
})();
