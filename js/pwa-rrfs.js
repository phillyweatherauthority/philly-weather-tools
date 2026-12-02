(function(){
var root=document.getElementById('pwa-rrfs');if(!root){return;}
var BASE='https://mag.ncep.noaa.gov/data/rrfs/';
var PHL_X=946,PHL_Y=321;
var img=root.querySelector('img'),dot=root.querySelector('.pwa-rrfs-dot'),meta=root.querySelector('.pwa-rrfs-meta'),slider=root.querySelector('.pwa-rrfs-hr'),lbl=root.querySelector('.pwa-rrfs-lbl'),playBtn=root.querySelector('.pwa-rrfs-play');
var st={p:'precip_rate_type',h:12,z:4.5,cyc:null,timer:null,failed:0};
function pad(n){return String(n).padStart(3,'0');}
function src(c,h,p){return BASE+c+'/rrfs_conus_'+pad(h)+'_'+p+'.gif';}
function candidates(){var now=new Date(),out=[];var t=new Date(now.getTime()-5*3600000);var hh=Math.floor(t.getUTCHours()/6)*6;for(var i=0;i<4;i++){out.push(String((hh-6*i+24)%24).padStart(2,'0'));}return out;}
function layout(){var W=img.naturalWidth||1248,H=img.naturalHeight||857,fw=root.querySelector('.pwa-rrfs-frame').clientWidth,scale=fw/W;
if(st.z){var z=st.z*scale,CX=st.z>3?952:930,CY=st.z>3?326:320;var tx=Math.min(0,Math.max(fw-W*z,fw/2-CX*z)),fh=fw*857/1248,ty=Math.min(0,Math.max(fh-H*z,fh/2-CY*z));img.style.width=W+'px';img.style.transform='translate('+tx+'px,'+ty+'px) scale('+z+')';dot.style.left=(tx+PHL_X*z)+'px';dot.style.top=(ty+PHL_Y*z)+'px';dot.style.display='block';}
else{img.style.width=W+'px';img.style.transform='scale('+scale+')';dot.style.left=(PHL_X*scale)+'px';dot.style.top=(PHL_Y*scale)+'px';dot.style.display='block';}}
var cache={},q=[],busy=0,want='';
function get(h,p){var u=src(st.cyc,h,p);if(!cache[u]){var i=new Image();i.decoding='async';cache[u]=i;i.addEventListener('load',function(){i.ok=1;});i.addEventListener('error',function(){i.bad=1;});i.src=u;}return cache[u];}
function warm(){q=[];var hs=[];for(var d=1;d<=6;d++){hs.push(st.h+d);}hs.push(st.h-1);for(var h=3;h<=84;h+=3){hs.push(h);}hs.forEach(function(h){if(h>=1&&h<=84){q.push(h);}});pump();}
function pump(){while(busy<3&&q.length){var h=q.shift(),u=src(st.cyc,h,st.p);if(cache[u]){continue;}busy++;var i=get(h,st.p);var done=function(){busy--;pump();};i.addEventListener('load',done);i.addEventListener('error',done);}}
function show(){slider.value=st.h;var u=src(st.cyc,st.h,st.p);want=u;var f=get(st.h,st.p);
if(f.ok){lbl.textContent='Hour +'+st.h;img.src=u;}else if(f.bad){lbl.textContent='Hour +'+st.h;meta.textContent='This frame is not available yet.';}else{lbl.textContent='Hour +'+st.h+' …';var go=function(){if(want===u){lbl.textContent='Hour +'+st.h;img.src=u;}};f.addEventListener('load',go);f.addEventListener('error',function(){if(want===u){lbl.textContent='Hour +'+st.h;meta.textContent='This frame is not available yet.';}});}
warm();}
img.addEventListener('load',function(){st.failed=0;layout();meta.textContent='NOAA RRFS, '+st.cyc+'Z run (the newest finished run), forecast hour +'+st.h+'. The map title shows the run date and valid time. Images: NOAA/NWS/NCEP Model Analysis and Guidance. Pink circle: Philadelphia. Switch to Full U.S. to see the color key.';});

function step(d){var h=st.h+d;if(h<1){h=84;}if(h>84){h=1;}st.h=h;show();}
root.querySelectorAll('[data-p]').forEach(function(b){b.addEventListener('click',function(){root.querySelectorAll('[data-p]').forEach(function(x){x.classList.remove('on');});b.classList.add('on');st.p=b.getAttribute('data-p');show();});});
root.querySelectorAll('[data-z]').forEach(function(b){b.addEventListener('click',function(){root.querySelectorAll('[data-z]').forEach(function(x){x.classList.remove('on');});b.classList.add('on');st.z=Number(b.getAttribute('data-z'));layout();});});
slider.addEventListener('input',function(){st.h=Number(slider.value);show();});
root.querySelector('.pwa-rrfs-prev').addEventListener('click',function(){stop();step(-1);});
root.querySelector('.pwa-rrfs-next').addEventListener('click',function(){stop();step(1);});
function stop(){if(st.timer){clearInterval(st.timer);st.timer=null;playBtn.textContent='Play';}}
playBtn.addEventListener('click',function(){if(st.timer){stop();return;}playBtn.textContent='Pause';st.timer=setInterval(function(){var f=cache[want];if(f&&!f.ok&&!f.bad){return;}step(st.h%3===0?3:3-st.h%3);},700);});
window.addEventListener('resize',layout);
function findRun(list,i){if(i>=list.length){meta.textContent='The NOAA model images could not be loaded right now. Try the links below.';return;}
var t=new Image();t.onload=function(){st.cyc=list[i];show();setTimeout(function(){root.querySelectorAll('[data-p]').forEach(function(b){get(st.h,b.getAttribute('data-p'));});},4000);};t.onerror=function(){findRun(list,i+1);};t.src=src(list[i],84,'sim_radar_comp')+'?t='+Math.floor(Date.now()/600000);}
findRun(candidates(),0);
})();
