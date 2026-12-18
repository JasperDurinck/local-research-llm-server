// Shared by every page: theme, API calls, the sidebar and small helpers. The session is an HttpOnly cookie, so no
// script ever holds a key. Text from the server is only put on the page as text (h), never as HTML.
const $=id=>document.getElementById(id);
const theme=localStorage.getItem('llm_theme'); if(theme)document.documentElement.dataset.theme=theme;
function h(tag,props,...kids){const e=document.createElement(tag);
 for(const [k,v] of Object.entries(props||{})){if(v==null||v===false)continue;if(k.startsWith('on'))e[k]=v;else if(k in e&&!['list','form'].includes(k)&&typeof v!=='string')e[k]=v;else if(k==='value')e.value=v;else if(k==='class')e.className=v;else e.setAttribute(k,v===true?'':v)}
 e.append(...kids.flat(9).filter(x=>x!=null&&x!==false));return e}
const fmt=n=>n==null?'–':n>=1e6?(n/1e6).toFixed(1)+' M':n>=1e4?Math.round(n/1e3)+' k':Math.round(n).toLocaleString('en');
const dur=s=>s==null?'–':s<60?(s<10?s.toFixed(1):Math.round(s))+' s':s<3600?Math.floor(s/60)+' min '+Math.round(s%60)+' s':(s/3600).toFixed(1)+' h';
const when=t=>t?new Date(t*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'never';
function toast(t){const o=$('toast');o&&o.remove();const e=h('div',{id:'toast',role:'status'},t);document.body.append(e);setTimeout(()=>e.remove(),3500)}
// the mascot, a bacteriophage (it only infects bacteria): idle blinks, busy walks, asleep has its eyes shut.
// The delay keeps the movement in step when a page redraws it.
function phage(size,mood='idle'){const N=(t,a,...k)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const x in a)e.setAttribute(x,a[x]);e.append(...k);return e};
 return N('svg',{class:'phage '+mood,viewBox:'0 0 32 32','aria-hidden':'true',style:`width:${size}px;height:${size}px;--t:-${Math.round(performance.now())}ms`},
  N('path',{class:'leg l',d:'M15 25 9.5 22.5 6 29'}),N('path',{class:'leg r',d:'M17 25 22.5 22.5 26 29'}),
  N('g',{class:'top'},N('path',{class:'leg',d:'M16 19v6'}),N('path',{class:'head',d:'M16 3 24 7.3V15.2L16 19.5 8 15.2V7.3Z'}),N('g',{class:'look'},N('g',{class:'eyes'},N('circle',{cx:12.8,cy:11.5,r:1.8}),N('circle',{cx:19.2,cy:11.5,r:1.8})))))}
// lab words for what the server is doing; always shown next to the real status, never instead of it
const LAB={load:['Thawing the sample','Warming up the incubator','Preparing the medium','Putting on gloves'],wait:['Waiting for the centrifuge','Queueing at the fume hood','Labelling tubes'],read:['Looking through the microscope','Reading the plate','Running the gel'],think:['Experimenting','Incubating','Testing a hypothesis','Checking the controls'],write:['Culturing','Pipetting','Growing colonies','Writing the lab notes']};
const labWord=(kind,ms)=>LAB[kind][Math.floor(ms/5000)%LAB[kind].length]+'…';
const LLM={me:null,
 headers:()=>({'Content-Type':'application/json','X-LLM-Web':'1',...(sessionStorage.getItem('llm_view')==='user'?{'X-LLM-View':'user'}:{})}),
 view(on){on?sessionStorage.setItem('llm_view','user'):sessionStorage.removeItem('llm_view');location.href='/'},
 async raw(path,opt={}){const r=await fetch(path,{...opt,headers:{...LLM.headers(),...(opt.headers||{})}});
  if(r.status===401&&LLM.me){location.href='/login?next='+encodeURIComponent(location.pathname+location.hash);throw new Error('signed out')}return r},
 async call(method,path,body){const r=await LLM.raw(path,{method,body:body===undefined?undefined:JSON.stringify(body)});const t=await r.text();let j;try{j=JSON.parse(t)}catch(e){j=t}
  if(!r.ok)throw new Error((j&&j.error&&j.error.message)||'error '+r.status);return j},
 get:p=>LLM.call('GET',p),post:(p,b={})=>LLM.call('POST',p,b),put:(p,b)=>LLM.call('PUT',p,b),patch:(p,b)=>LLM.call('PATCH',p,b),del:p=>LLM.call('DELETE',p,{}),
 // run an action from a button: disabled while it runs, errors shown
 act:(fn,done)=>async ev=>{const b=ev&&ev.currentTarget;if(b&&b.tagName==='BUTTON')b.disabled=true;try{const r=await fn(ev);if(done)toast(done);return r}catch(e){toast(e.message)}finally{if(b)b.disabled=false}},
 async signOut(){sessionStorage.removeItem('llm_view');await fetch('/v1/logout',{method:'POST',headers:LLM.headers()});location.href='/login'},
 poll(fn,ms){const go=async()=>{let next;if(!document.hidden)try{next=await fn()}catch(e){}setTimeout(go,typeof next==='number'?next:ms)};go()},
 async start(active){ // sign-in check + page frame; returns the account
  const old=localStorage.getItem('llm_key'); // older versions kept the key here: swap it for a session
  if(old){await fetch('/v1/login',{method:'POST',headers:LLM.headers(),body:JSON.stringify({key:old})}).catch(()=>{});localStorage.removeItem('llm_key')}
  let r;try{r=await fetch('/v1/me',{headers:LLM.headers()})}catch(e){document.body.textContent='The server is not reachable.';throw e}
  if(!r.ok){location.href='/login?next='+encodeURIComponent(location.pathname+location.hash);return new Promise(()=>{})}
  const me=LLM.me=await r.json(),admin=me.role==='admin';
  const nav=[['/','Home'],['/chat','Chat'],['/projects','Projects'],...(me.bookings&&me.bookings!=='no'?[['/bookings','Bookings']]:[]),['/models','Models'],['/usage','Usage'],...(admin?[['/status','Status']]:[]),['/settings','Settings']];
  const menu=h('div',{class:'menu',hidden:true,id:'whomenu'},h('a',{href:'/settings#account'},'Account and API keys'),h('a',{href:'/v1/help',target:'_blank'},'API guide'),admin&&h('button',{onclick:()=>LLM.view(true)},'View as a normal user'),h('button',{onclick:LLM.signOut},'Sign out'));
  const side=h('aside',{id:'side'},h('a',{class:'brand',href:'/'},phage(24),'local-cpu-llm'),nav.map(([u,t])=>h('a',{class:'nav'+(u===active?' on':''),href:u},t)),h('div',{id:'extra'}),
   h('div',{id:'who'},menu,h('button',{class:'plain',onclick:e=>{e.stopPropagation();menu.hidden=!menu.hidden;menu.style.bottom='44px'}},me.name+(admin?' · admin':''))));
  document.addEventListener('click',()=>{menu.hidden=true});
  const main=$('main');if(me.viewing_as_user)main.prepend(h('div',{id:'viewbar'},h('span',null,'You see what a normal user sees, with your own chats and projects.'),h('button',{class:'small',onclick:()=>LLM.view(false)},'Back to admin')));const shell=h('div',{class:'shell'});document.body.prepend(h('button',{id:'burger','aria-label':'Menu',onclick:e=>{e.stopPropagation();side.classList.toggle('open')}},'☰'),shell);shell.append(side,main);main.onclick=()=>side.classList.remove('open');
  return me}};
// what the server says about a model that is being loaded: {model, percent, elapsed_s, left_s}
function loadText(l){return 'Loading '+l.model+': '+l.percent+'%'+(l.percent>=99?', almost ready':l.left_s!=null?', about '+dur(Math.max(1,l.left_s))+' left':'')}
function loadBar(l){return h('div',{class:'loading'},h('div',{class:'smalltext muted'},loadText(l)),h('div',{class:'bar',role:'progressbar','aria-valuenow':String(l.percent),'aria-valuemin':'0','aria-valuemax':'100','aria-label':'Loading '+l.model},h('i',{style:`width:${l.percent}%`})))}
const pausedText=p=>'Paused: '+p.why+'. It goes on by itself.';
function field(label,help,control){return h('div',{class:'field'},h('div',null,h('div',null,label),help&&h('div',{class:'help'},help)),h('div',null,control))}
function showSecret(title,secret,note){const d=h('dialog',null,h('h2',null,title),h('p',{class:'muted'},note||'Copy it now. It is shown only once.'),h('pre',null,secret),h('div',{class:'row'},h('button',{class:'primary',onclick:()=>{navigator.clipboard&&navigator.clipboard.writeText(secret).then(()=>toast('Copied'))}},'Copy'),h('button',{onclick:()=>{d.close();d.remove()}},'Close')));document.body.append(d);d.showModal()}
function ask(title,text,yes){return new Promise(res=>{const d=h('dialog',null,h('h2',null,title),h('p',{class:'muted'},text),h('div',{class:'row'},h('button',{class:'primary',onclick:()=>end(true)},yes),h('button',{onclick:()=>end(false)},'Cancel')));const end=v=>{d.close();d.remove();res(v)};d.oncancel=()=>end(false);document.body.append(d);d.showModal()})}
function table(cols,rows,empty){return rows.length?h('div',{class:'scroll'},h('table',null,h('thead',null,h('tr',null,cols.map(c=>h('th',{class:c.num?'num':''},c.t)))),h('tbody',null,rows.map(r=>h('tr',null,cols.map(c=>h('td',{class:c.num?'num':''},c.v(r)))))))):h('p',{class:'muted'},empty)}
// one-series chart: pts [{y,label}], kind line | bars
function chart(svg,pts,o={}){const W=svg.clientWidth||600,H=150,L=44,R=6,T=8,B=18,mx=o.max||Math.max(...pts.map(p=>p.y||0),0)*1.08||1,n=Math.max(pts.length,o.n||1),bw=(W-L-R)/n,X=i=>L+bw*(i+n-pts.length+.5),Y=v=>T+(H-T-B)*(1-Math.min(v,mx)/mx);
 svg.setAttribute('viewBox',`0 0 ${W} ${H}`);const N=(t,a,txt)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const k in a)e.setAttribute(k,a[k]);if(txt!=null)e.textContent=txt;return e},out=[];
 for(const g of [0,.5,1])out.push(N('line',{x1:L,x2:W-R,y1:Y(mx*g),y2:Y(mx*g),stroke:'var(--grid)'}),N('text',{x:L-6,y:Y(mx*g)+4,'text-anchor':'end'},mx*g>=1e4?fmt(mx*g):(mx*g).toFixed(mx<10?1:0)));
 if(o.kind==='bars')pts.forEach((p,i)=>{const b=N('rect',{x:X(i)-Math.min(bw*.36,16),y:Y(p.y),width:Math.min(bw*.72,32),height:Math.max(0,Y(0)-Y(p.y)),fill:'var(--s1)',rx:2});b.append(N('title',{},p.label));out.push(b)});
 else out.push(N('path',{d:pts.map((p,i)=>(i?'L':'M')+X(i).toFixed(1)+' '+Y(p.y||0).toFixed(1)).join(''),fill:'none',stroke:'var(--s1)','stroke-width':2}));
 if(o.ends)out.push(N('text',{x:L,y:H-3},o.ends[0]),N('text',{x:W-R,y:H-3,'text-anchor':'end'},o.ends[1]));svg.replaceChildren(...out)}
