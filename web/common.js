// Shared by every page: theme, API calls, the sidebar and small helpers. The session is an HttpOnly cookie, so no
// script ever holds a key. Text from the server is only put on the page as text (h), never as HTML.
const SITE=document.documentElement.dataset.site||'local-research-llm-server',ABOUT=document.documentElement.dataset.about; // set by an admin: Settings, Name
const $=id=>document.getElementById(id);
const theme=localStorage.getItem('llm_theme'); if(theme)document.documentElement.dataset.theme=theme;
function h(tag,props,...kids){const e=document.createElement(tag);
 for(const [k,v] of Object.entries(props||{})){if(v==null||v===false)continue;if(k.startsWith('on'))e[k]=v;else if(k in e&&!['list','form'].includes(k)&&typeof v!=='string')e[k]=v;else if(k==='value')e.value=v;else if(k==='class')e.className=v;else e.setAttribute(k,v===true?'':v)}
 e.append(...kids.flat(9).filter(x=>x!=null&&x!==false));return e}
const fmt=n=>n==null?'–':n>=1e6?(n/1e6).toFixed(1)+' M':n>=1e4?Math.round(n/1e3)+' k':Math.round(n).toLocaleString('en');
const dur=s=>s==null?'–':s<60?(s<10?s.toFixed(1):Math.round(s))+' s':s<3600?Math.floor(s/60)+' min '+Math.round(s%60)+' s':(s/3600).toFixed(1)+' h';
const when=t=>t?new Date(t*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'never';
function toast(t){const o=$('toast');o&&o.remove();const e=h('div',{id:'toast',role:'status'},t);document.body.append(e);setTimeout(()=>e.remove(),3500)}
// the mascots: [name, colour of the tab icon, eyes [x1,x2,y], drawing]. Each part is [class, path]: line and thin are strokes,
// body is filled, pale is a lighter fill; l and r are legs, tail wiggles. To add one: a line here and a colour --m-<id> in style.css.
const MASCOTS={
 phage:['Virus','#2f6f62',[12.8,19.2,11.5],[['line l','M15 25 9.5 22.5 6 29'],['line r','M17 25 22.5 22.5 26 29']],[['line','M16 19v6'],['body','M16 3 24 7.3V15.2L16 19.5 8 15.2V7.3Z']]],
 bacterium:['Bacterium','#b8662b',[14.6,20.4,13.6],[],[['thin tail','M7.500 21.500C5 21.500 6 24.500 3.800 24.500S3 27 1 27'],['thin tail','M10 24.500C10 27 7.500 26 7.500 28.500S5.500 30 5 31'],['thin','M18.100 22.100L20.100 24.200M8.900 12.900L6.800 10.900M21.100 19.100L23.100 21.100M11.900 9.900L9.900 7.900M24.100 16.100L26.200 18.100M14.900 6.900L12.900 4.800M27 10.500H29.900M25.100 5.900L27.100 3.900M20.500 4V1.100'],['body','M7.900 13.900L15.900 5.900A6.500 6.500 0 0 1 25.100 15.100L17.100 23.100A6.500 6.500 0 0 1 7.900 13.900Z']]],
 amoeba:['Amoeba','#7a5ba6',[12.8,19.2,15],[],[['body','M15 6C19 3.500 21 7.500 22.500 9.500C24.500 12 29.500 10.500 29 14.500C28.600 17.500 25 17.500 25 20C25 23 28 25 25 27C22 29 20 25 17 25C14 25 12.500 29 9 27.500C5.500 26 8.500 22.500 7 20C5.500 17.500 2 17.500 2.700 14C3.400 10.800 7.500 12.500 9.500 11C11.500 9.500 11.500 8 15 6Z'],['spot','M17.700 21a1.900 1.900 0 1 0 3.800 0a1.900 1.900 0 1 0-3.800 0Z']]],
 drug:['Drug','#b8456b',[12.8,19.2,10],[['line l','M13 25v4'],['line r','M19 25v4']],[['body','M8.500 14.500V11A7.500 7.500 0 0 1 23.500 11V14.500Z'],['pale','M8.500 14.500H23.500V18A7.500 7.500 0 0 1 8.500 18Z']]]};
const mascotId=()=>{const v=localStorage.getItem('llm_mascot');return Object.hasOwn(MASCOTS,v||'')?v:'phage'};
// idle blinks, busy moves, asleep has its eyes shut. The delay --t keeps the movement in step when a page redraws it.
function mascot(size,mood='idle',id){const N=(t,a,...k)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const x in a)e.setAttribute(x,a[x]);e.append(...k);return e},own=!id,[,,[x1,x2,y],under,top]=MASCOTS[id=id||mascotId()],P=l=>l.map(([c,d])=>N('path',{class:c,d}));
 const e=N('svg',{class:`mascot ${id} ${mood}`,viewBox:'0 0 32 32','aria-hidden':'true',style:`width:${size}px;height:${size}px;--t:-${Math.round(performance.now())}ms`},...P(under),N('g',{class:'top'},...P(top),N('g',{class:'look'},N('g',{class:'eyes'},N('circle',{cx:x1,cy:y,r:1.8}),N('circle',{cx:x2,cy:y,r:1.8})))));
 if(own)e.dataset.size=size;return e}
function tabIcon(){const [,c,[x1,x2,y],under,top]=MASCOTS[mascotId()],l=document.querySelector('link[rel=icon]');if(!l)return;if(mascotId()==='phage'){l.href='/static/favicon.svg';return}
 const at={line:'fill="none" stroke-width="2.8"',thin:'fill="none" stroke-width="2.4"',body:`fill="${c}" stroke-width="2"`,pale:'fill="#fff" stroke-width="2"',spot:'fill="#fff" opacity=".4" stroke="none"'};
 l.href='data:image/svg+xml,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><g stroke="${c}" stroke-linecap="round" stroke-linejoin="round">${[...under,...top].map(([k,d])=>`<path d="${d}" ${at[k.split(' ')[0]]}/>`).join('')}</g><circle cx="${x1}" cy="${y}" r="2" fill="#fff"/><circle cx="${x2}" cy="${y}" r="2" fill="#fff"/></svg>`)}
function setMascot(id){localStorage.setItem('llm_mascot',id);document.querySelectorAll('.mascot[data-size]').forEach(e=>e.replaceWith(mascot(+e.dataset.size,['busy','asleep'].find(m=>e.classList.contains(m)))));tabIcon()}
tabIcon();
// lab words for what the server is doing; always shown next to the real status, never instead of it
const LAB={load:['Thawing the sample','Warming up the incubator','Preparing the medium','Putting on gloves'],wait:['Waiting for the centrifuge','Queueing at the fume hood','Labelling tubes'],read:['Looking through the microscope','Reading the plate','Running the gel'],think:['Experimenting','Incubating','Testing a hypothesis','Checking the controls'],write:['Culturing','Pipetting','Growing colonies','Writing the lab notes']};
const OWN={phage:'Looking for a host',bacterium:'Dividing',amoeba:'Stretching out',drug:'Dissolving'}; // one of its own while thinking
const labWord=(kind,ms)=>{const l=kind==='think'?[...LAB.think,OWN[mascotId()]]:LAB[kind];return l[Math.floor(ms/5000)%l.length]+'…'};
const LLM={me:null,
 headers:()=>({'Content-Type':'application/json','X-LLM-Web':'1',...(sessionStorage.getItem('llm_view')==='user'?{'X-LLM-View':'user'}:{})}),
 view(on){on?sessionStorage.setItem('llm_view','user'):sessionStorage.removeItem('llm_view');location.href='/'},
 // an id from someone else's chat must not turn one address into another one ("../../admin/..."): browsers resolve the dots before they send
 safe(p){if(String(p).replace(/[\t\n\r]/g,'').split(/[?#]/)[0].split(/[\/\\]/).some(x=>/^\.{1,2}$/.test(x.replace(/%2e/gi,'.'))))throw new Error('This address is not allowed');return p},
 async raw(path,opt={}){const r=await fetch(LLM.safe(path),{...opt,headers:{...LLM.headers(),...(opt.headers||{})}});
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
  if(me.terms.ask)await rules(true); // the server refuses everything else until then
  const nav=[['/','Home'],['/chat','Chat'],...(me.talks?[['/messages','Messages']]:[]),['/agents','Agents'],['/projects','Projects'],['/settings','Settings']],rest=[['/tools','Tools'],...(me.calendar?[['/calendar','Calendar']]:[]),['/models','Models'],['/usage','Usage'],...(admin?[['/storage','Storage']]:[]),...(me.load?[['/status','Status']]:[]),['/api','API'],...(me.cli?[['/console','Command line']]:[])];
  // the rest is folded; it opens by itself on one of its pages, and stays as it was left
  const link=([u,t])=>h('a',{class:'nav'+(u===active?' on':''),href:u},t),more=h('details',{class:'more',open:rest.some(([u])=>u===active)||localStorage.getItem('llm_more')==='1'},h('summary',{class:'nav',onclick:()=>localStorage.setItem('llm_more',more.open?'0':'1')},'More'),rest.map(link));
  const menu=h('div',{class:'menu',hidden:true,id:'whomenu'},h('a',{href:'/settings#account'},'Account and API keys'),(me.data||admin)&&h('a',{href:'/data'},'Your data'),h('a',{href:'/guide'},'Guide'),h('button',{onclick:()=>LLM.tour()},'Show me around'),me.terms.on&&h('button',{onclick:()=>rules()},'Rules of this server'),admin&&h('button',{onclick:()=>LLM.view(true)},'View as a normal user'),h('button',{onclick:LLM.signOut},'Sign out'));
  const side=h('aside',{id:'side'},h('a',{class:'brand',href:'/'},mascot(24),h('span',null,SITE)),nav.map(link),more,h('div',{id:'extra'}),
   me.load&&h('a',{id:'load',href:'/status',title:'How busy the machine is'}),h('div',{id:'who'},menu,h('button',{class:'plain',onclick:e=>{e.stopPropagation();menu.hidden=!menu.hidden;menu.style.bottom='44px'}},me.name+(admin?' · admin':''))));
  document.addEventListener('click',()=>{menu.hidden=true});
  const main=$('main');if(me.viewing_as_user)main.prepend(h('div',{id:'viewbar'},h('span',null,'You see what a normal user sees, with your own chats and projects.'),h('button',{class:'small',onclick:()=>LLM.view(false)},'Back to admin')));const shell=h('div',{class:'shell'});document.body.prepend(h('button',{id:'burger','aria-label':'Menu',onclick:e=>{e.stopPropagation();side.classList.toggle('open')}},'☰'),shell);shell.append(side,main);main.onclick=()=>side.classList.remove('open');if(me.load)LLM.poll(async()=>{const l=await LLM.get('/v1/load');$('load').replaceChildren(h('i',{class:'dot '+l.state}),loadState(l))},5000);
  // how many messages are unread, in the menu and in the title of the tab
  if(me.talks){const title=document.title,a=side.querySelector('a[href="/messages"]');LLM.unread=async()=>{const n=(await LLM.get('/v1/talks?count=1')).unread;a.replaceChildren('Messages',...(n?[h('span',{class:'tag on',style:'margin-left:8px'},n>99?'99+':String(n))]:[]));document.title=(n?`(${n}) `:'')+title};LLM.poll(()=>LLM.unread().then(()=>undefined),15000)}
  // closed, or less computing power: now or soon, on every page, until someone has read it
  if(me.notice){const n=me.notice,k=n.id+'@'+n.start,t=x=>new Date(x*1000),same=t(n.start).toDateString()===t(n.end).toDateString(),d=x=>t(x).toDateString()===new Date().toDateString()?'today ':t(x).toLocaleDateString(undefined,{weekday:'long',day:'numeric',month:'long'})+' ',c=x=>t(x).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hourCycle:'h23'}),now=n.start*1000<Date.now();
   if(localStorage.getItem('llm_notice')!==k){const b=h('div',{class:'topnotice'+(n.kind==='down'?' down':''),role:'status'},h('span',{class:'grow'},h('b',null,n.kind==='down'?(now?'The server is closed ':'The server will be closed '):`${n.share}% of the ${{cpu:'processor',gpu:'graphics cards',all:'computing power'}[n.device]} is available `),now?'until '+(same?'':d(n.end))+c(n.end):d(n.start)+c(n.start)+' – '+(same?'':d(n.end))+c(n.end),': '+n.title),h('a',{href:'/calendar'},'Calendar'),h('button',{class:'plain small','aria-label':'Hide this',onclick:()=>{localStorage.setItem('llm_notice',k);b.remove()}},'✕'));document.body.prepend(b);document.body.classList.add('noticed');new MutationObserver(()=>{if(!b.isConnected)document.body.classList.remove('noticed')}).observe(document.body,{childList:true})}}
  if(sessionStorage.getItem('llm_tour')!=null)LLM.tour(true);
  return me},
 // the tour with the mascot (tour.js); it goes on after each page
 tour(on){if(!on)sessionStorage.setItem('llm_tour','0');if($('tour'))return;document.body.append(h('script',{src:'/static/tour.js?'+Date.now()}))}};
// the rules of this server. ask: the first time, in front of everything; nothing goes on before someone agrees
async function rules(ask){const t=await LLM.get('/v1/terms'),lines=t.text.split('\n'),body=h('div',{class:'rules'});let ul=null;for(const l of lines){const m=l.match(/^\s*[-*]\s+(.*)/);if(m){if(!ul)body.append(ul=h('ul'));ul.append(h('li',null,m[1]))}else{ul=null;if(l.trim())body.append(h('p',null,l))}}
 if(!ask)return popup(h('h2',null,t.title),body,t.agreed&&h('p',{class:'muted smalltext'},'You agreed on '+when(t.agreed)+'.'));
 return new Promise(ok=>{const err=h('p',{class:'bad',role:'alert'}),box=h('input',{type:'checkbox',onchange:()=>{yes.disabled=!box.checked}}),yes=h('button',{class:'primary',disabled:true,onclick:async()=>{yes.disabled=true;try{await LLM.post('/v1/terms',{id:t.id});d.close();d.remove();LLM.me.terms.ask=false;ok()}catch(e){err.textContent=e.message;if(/changed just now/.test(e.message))setTimeout(()=>location.reload(),1500);yes.disabled=false}}},'Start'),d=h('dialog',{class:'wide welcome'},h('div',{class:'row',style:'flex-wrap:nowrap;align-items:center;gap:16px'},mascot(72,'busy'),h('div',null,h('h2',null,t.title),h('div',{class:'muted'},SITE))),body,h('label',{class:'agree'},box,'I have read this and I agree'),err,h('div',{class:'row'},yes,h('button',{class:'plain',onclick:LLM.signOut},'Sign out')));d.oncancel=e=>e.preventDefault();d.onclose=()=>{if(LLM.me.terms.ask)location.reload()};document.body.append(d);d.showModal();box.focus()})}
// what the server says about a model that is being loaded: {model, percent, elapsed_s, left_s}
function loadText(l){return 'Loading '+l.model+': '+l.percent+'%'+(l.percent>=99?', almost ready':l.left_s!=null?', about '+dur(Math.max(1,l.left_s))+' left':'')}
function loadBar(l){return h('div',{class:'loading'},h('div',{class:'smalltext muted'},loadText(l)),h('div',{class:'bar',role:'progressbar','aria-valuenow':String(l.percent),'aria-valuemin':'0','aria-valuemax':'100','aria-label':'Loading '+l.model},h('i',{style:`width:${l.percent}%`})))}
// how busy the machine is, from /v1/load
function loadState(l){return {free:'Free',busy:`Busy, ${l.running} running`,waiting:`Busy, ${l.waiting} waiting`,loading:'Loading a model',paused:'Paused',other_programs:'Busy with other programs'}[l.state]||l.state}
// replace the content of a scrolling box without losing the place
function swap(el,...kids){const y=el.scrollTop;el.replaceChildren(...kids.flat(9).filter(x=>x!=null&&x!==false));el.scrollTop=y}
const finds=(text,q)=>q.toLowerCase().split(/\s+/).every(w=>text.toLowerCase().includes(w));
const pausedText=p=>'Paused: '+p.why+'. It goes on by itself.';
function field(label,help,control){return h('div',{class:'field'},h('div',null,h('div',null,label),help&&h('div',{class:'help'},help)),h('div',null,control))}
// a list to search in, about five rows high: items have name and description, row(item) draws one; nothing is shown if there are none.
// Rows that do not match are only hidden, so what is ticked in them stays ticked.
function picker(items,row,none){const rows=items.map(i=>[i,row(i)]),empty=h('p',{class:'muted smalltext',hidden:true,style:'padding:10px 12px;margin:0'},'Nothing found.'),n=h('span',{class:'muted smalltext'}),list=h('div',{class:'choices'},rows.map(r=>r[1]),empty),
 q=h('input',{type:'search',placeholder:'Search tools','aria-label':'Search tools',onkeydown:e=>{if(e.key==='Enter')e.preventDefault()},oninput:()=>{let k=0;for(const [i,e] of rows){e.hidden=!finds((i.name+' '+i.set+' '+(i.host||'')+' '+i.description).replace(/_/g,' '),q.value);k+=!e.hidden}empty.hidden=k>0;list.scrollTop=0;count()}}),
 count=()=>{const on=list.querySelectorAll('input:checked').length,k=rows.filter(r=>!r[1].hidden).length;n.textContent=(k<rows.length?k+' of ':'')+rows.length+(rows.length===1?' tool':' tools')+(on?', '+on+' on':'')};list.addEventListener('change',count);count();
 return {box:items.length?h('div',{class:'picker'},h('div',{class:'row'},q,n),list):none}}
// a larger window over the page, with an exit button that stays in the corner while you scroll
function popup(...k){const x=h('button',{type:'button',class:'plain exit','aria-label':'Close this window',title:'Close (Esc)',onclick:()=>d.close()},'✕'),d=h('dialog',{class:'wide'},x,...k);d.onclose=()=>d.remove();document.body.append(d);d.showModal();(d.querySelector('input:not([disabled]),textarea,select')||x).focus();return d}
function showSecret(title,secret,note){const d=h('dialog',null,h('h2',null,title),h('p',{class:'muted'},note||'Copy it now. It is shown only once.'),h('pre',null,secret),h('div',{class:'row'},h('button',{class:'primary',onclick:()=>{navigator.clipboard&&navigator.clipboard.writeText(secret).then(()=>toast('Copied'))}},'Copy'),h('button',{onclick:()=>{d.close();d.remove()}},'Close')));document.body.append(d);d.showModal()}
function ask(title,text,yes){return new Promise(res=>{const d=h('dialog',null,h('h2',null,title),h('p',{class:'muted'},text),h('div',{class:'row'},h('button',{class:'primary',onclick:()=>end(true)},yes),h('button',{onclick:()=>end(false)},'Cancel')));const end=v=>{d.close();d.remove();res(v)};d.oncancel=()=>end(false);document.body.append(d);d.showModal()})}
// a table. Long ones scroll in their own box, with the heading in view, and get a search field (o.find false: the page has its own)
function table(cols,rows,empty,o={}){const t=tableBox(cols,rows,empty);if(rows.length<=10||o.find===false)return t;const n=h('span',{class:'muted smalltext'},rows.length+' in total'),tr=[...t.querySelectorAll('tbody tr')];
 return h('div',null,h('div',{class:'row find'},h('input',{type:'search',placeholder:'Search','aria-label':'Search this list',oninput:e=>{let k=0;for(const r of tr){r.hidden=!finds([...r.cells].map(c=>{const s=c.querySelector('select');return s?s.value:c.textContent}).join(' '),e.target.value);k+=!r.hidden}n.textContent=e.target.value.trim()?k+' of '+tr.length:tr.length+' in total';t.scrollTop=0}}),n),t)}
function tableBox(cols,rows,empty){return rows.length?h('div',{class:'scroll tall',tabindex:rows.length>10?'0':null},h('table',null,h('thead',null,h('tr',null,cols.map(c=>h('th',{class:c.num?'num':''},c.t)))),h('tbody',null,rows.map(r=>h('tr',null,cols.map(c=>h('td',{class:c.num?'num':''},c.v(r)))))))):h('p',{class:'muted'},empty)}
// one-series chart: pts [{y,label}], kind line | bars
function chart(svg,pts,o={}){const W=svg.clientWidth||600,H=150,L=44,R=6,T=8,B=18,mx=o.max||Math.max(...pts.map(p=>p.y||0),0)*1.08||1,n=Math.max(pts.length,o.n||1),bw=(W-L-R)/n,X=i=>L+bw*(i+n-pts.length+.5),Y=v=>T+(H-T-B)*(1-Math.min(v,mx)/mx);
 svg.setAttribute('viewBox',`0 0 ${W} ${H}`);const N=(t,a,txt)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',t);for(const k in a)e.setAttribute(k,a[k]);if(txt!=null)e.textContent=txt;return e},out=[];
 for(const g of [0,.5,1])out.push(N('line',{x1:L,x2:W-R,y1:Y(mx*g),y2:Y(mx*g),stroke:'var(--grid)'}),N('text',{x:L-6,y:Y(mx*g)+4,'text-anchor':'end'},mx*g>=1e4?fmt(mx*g):(mx*g).toFixed(mx<10?1:0)));
 if(o.kind==='bars')pts.forEach((p,i)=>{const b=N('rect',{x:X(i)-Math.min(bw*.36,16),y:Y(p.y),width:Math.min(bw*.72,32),height:Math.max(0,Y(0)-Y(p.y)),fill:'var(--s1)',rx:2});b.append(N('title',{},p.label));out.push(b)});
 else out.push(N('path',{d:pts.map((p,i)=>(i?'L':'M')+X(i).toFixed(1)+' '+Y(p.y||0).toFixed(1)).join(''),fill:'none',stroke:'var(--s1)','stroke-width':2}));
 if(o.ends)out.push(N('text',{x:L,y:H-3},o.ends[0]),N('text',{x:W-R,y:H-3,'text-anchor':'end'},o.ends[1]));svg.replaceChildren(...out)}
