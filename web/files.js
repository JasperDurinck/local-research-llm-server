// Files and speech for the chat: reading pictures and sound in the browser, sending them, and playing answers aloud.
// A picture is drawn again before it leaves the browser: smaller, and without hidden data such as the place where a photo was taken.
const Files={
 async send(path,body,type){const {'Content-Type':_,...hd}=LLM.headers(),r=await fetch(LLM.safe(path),{method:'POST',headers:type?{...hd,'Content-Type':type}:hd,body});
  if(!r.ok){const j=await r.json().catch(()=>({}));throw new Error(j.error?j.error.message:'error '+r.status)}return r},
 isPicture:f=>/^image\//.test(f.type),
 async picture(f){let b;try{b=await createImageBitmap(f)}catch(e){throw new Error(f.name+': the browser cannot open this picture')}
  const k=Math.min(1,1568/Math.max(b.width,b.height)),c=h('canvas');c.width=Math.max(1,Math.round(b.width*k));c.height=Math.max(1,Math.round(b.height*k));const x=c.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,c.width,c.height);x.drawImage(b,0,0,c.width,c.height);b.close();
  const out=t=>new Promise(r=>c.toBlob(r,t,.9));let o=f.type==='image/png'?await out('image/png'):null;if(!o||o.size>1.5e6)o=await out('image/jpeg');return o},
 async upload(f,c,me){const pic=Files.isPicture(f);if(c.temp)return Files.carry(f,pic,me);if(!pic&&f.size>me.media.max_mb*2**20)throw new Error(f.name+' is larger than '+me.media.max_mb+' MB');
  const q=new URLSearchParams({name:f.name||(pic?'picture':'file'),chat:c.id,owner:c.owner||me.name});return (await Files.send('/v1/attachments?'+q,pic?await Files.picture(f):f,'application/octet-stream')).json()},
 // for a temporary chat: the server only looks at the file and forgets it; the file stays in this page and goes along with each question
 async carry(f,pic,me){if(!pic&&f.size>me.media.max_mb*2**20)throw new Error(f.name+' is larger than '+me.media.max_mb+' MB');const b=pic?await Files.picture(f):f,v=await (await Files.send('/v1/attachments?'+new URLSearchParams({name:f.name||'picture',keep:'0'}),b,'application/octet-stream')).json();
  const data=await new Promise((ok,no)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=()=>no(new Error('This file cannot be read'));r.readAsDataURL(b)});return {...v,id:'here_'+Math.random().toString(36).slice(2),data:data.replace(/^data:[^;,]*;base64,/,m=>m.length>13?m:'data:application/octet-stream;base64,')}},
 part:f=>!f.data?{type:'attachment',id:f.id,...(f.only?{pages:f.only}:{})}:f.kind==='image'?{type:'image_url',image_url:{url:f.data}}:{type:'file',file:{filename:f.name,file_data:f.data},...(f.only?{pages:f.only}:{})},
 src:(f,x='')=>f.data||'/v1/attachments/'+encodeURIComponent(f.id)+'/content'+x,
 // sound as WAV, 16 kHz, one channel: what speech models take, whatever the browser recorded
 async wav(blob){const A=window.AudioContext||window.webkitAudioContext,ctx=new A();let s;try{s=await ctx.decodeAudioData(await blob.arrayBuffer())}catch(e){throw new Error('This recording cannot be read')}finally{ctx.close()}
  const rate=16000,off=new OfflineAudioContext(1,Math.max(1,Math.ceil(s.duration*rate)),rate),src=off.createBufferSource();src.buffer=s;src.connect(off.destination);src.start();const d=(await off.startRendering()).getChannelData(0),v=new DataView(new ArrayBuffer(44+d.length*2)),t=(p,x)=>[...x].forEach((ch,i)=>v.setUint8(p+i,ch.charCodeAt(0)));
  t(0,'RIFF');v.setUint32(4,36+d.length*2,true);t(8,'WAVEfmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true);t(36,'data');v.setUint32(40,d.length*2,true);
  d.forEach((x,i)=>v.setInt16(44+i*2,Math.max(-1,Math.min(1,x))*32767,true));return new Blob([v],{type:'audio/wav'})},
 async listen(blob){const f=new FormData();f.append('file',await Files.wav(blob),'recording.wav');return (await (await Files.send('/v1/audio/transcriptions',f)).json()).text},
 // the text of an answer as it would be read aloud, in pieces: the first one short, so that it starts soon
 spoken(el){const c=el.cloneNode(true);c.querySelectorAll('.codeblock,pre,button').forEach(x=>x.replaceWith(' '));c.querySelectorAll('p,li,h1,h2,h3,h4,tr,div').forEach(x=>x.append('\n'));c.querySelectorAll('td,th').forEach(x=>x.append(', '));
  const out=[];let cur='';for(const s of c.textContent.match(/[^\n]+?(?:[.!?](?=\s)|\n|$)\s*/g)||[]){if(cur&&(cur+s).length>(out.length?280:120)){out.push(cur);cur=''}cur+=s}return [...out,cur].map(x=>x.trim()).filter(x=>/[\p{L}\p{N}]/u.test(x))},
 playing:null,
 stop(){const p=Files.playing;Files.playing=null;if(p){p.on=false;p.audio.pause();p.done()}},
 async say(parts,done){Files.stop();const p=Files.playing={on:true,audio:new Audio(),done},get=i=>i<parts.length?Files.send('/v1/audio/speech',JSON.stringify({input:parts[i].slice(0,4000)}),'application/json').then(r=>r.blob()):null;let next=get(0);
  try{for(let i=0;next&&p.on;i++){const b=await next.catch(()=>get(i));if(!p.on)break;next=get(i+1);if(next)next.catch(()=>{});const u=URL.createObjectURL(b);p.audio.src=u;await new Promise((ok,no)=>{p.audio.onended=p.audio.onpause=ok;p.audio.onerror=()=>no(new Error('This sound cannot be played'));p.audio.play().catch(no)});URL.revokeObjectURL(u)}}
  catch(e){if(p.on)toast(e.message)}if(Files.playing===p)Files.stop()}};
