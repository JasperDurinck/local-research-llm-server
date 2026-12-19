// The tour: the mascot walks through the real pages and points at what matters. It is loaded only while the tour runs (LLM.tour in common.js);
// where it is, is kept in this tab, so it goes on after each page. A step whose part is not there is skipped.
(()=>{const me=LLM.me,nav=u=>`#side a.nav[href="${u}"]`,more=()=>{const d=document.querySelector('.more');if(d)d.open=true};
 const STEPS=[
  {at:'/',say:`Hi ${me.name}! I live on this server. I'll show you the parts that matter. It takes about a minute.`,yes:'Let’s go',mood:'busy'},
  {at:'/chat',on:'#box',say:'This is where you ask. Write as you would to a colleague: say what you want, and paste the text it is about. The model is local: what you write stays on this server, unless you let a tool send something elsewhere.'},
  {at:'/chat',on:'#model',say:'Here you choose who answers. A larger model knows more but is slower. The first answer takes longer, because the model still has to wake up.'},
  {at:'/chat',on:'#thinkwrap',say:'“Think first” lets the model reason before it answers. Better for hard questions, but slower.'},
  {at:'/chat',on:'#attach',say:'Add a file here, or just drop it in the window.'},
  {at:'/chat',on:'#ctx',say:'This is how full its head is. Near 100% it can no longer follow: shorten the chat under Options, or start a new one.'},
  {at:'/chat',on:'#more',say:'Options: which tools it may use, how long the answer may be, and your own instructions for this chat.'},
  {at:'/chat',on:'#extra',side:1,say:'Your chats. They are private. With ⋯ next to a chat you can rename, share, archive or delete it.'},
  {at:'/chat',on:'#temp',say:'A temporary chat is never stored: gone when you close the page. Good for a quick question, or for something you do not want to keep.'},
  {at:'/chat',on:'#who',side:1,say:'Click your name to see where your data is stored, how it is protected, and what is kept for how long.'},
  {at:'/agents',on:nav('/agents'),side:1,say:'Agents are the model with one job: their own instructions, tools and memory. Make one for something you do often, and share it with colleagues.'},
  {at:'/agents',on:nav('/projects'),side:1,say:'A project keeps chats, files and results together, alone or with others.'},
  {at:'/agents',on:nav('/messages'),side:1,say:'Write to your colleagues here. No model reads along.'},
  {at:'/agents',on:'.more',side:1,before:more,say:'The rest is under More: your own tools, the models, what you used, and the API for your programs.'},
  {at:'/agents',on:nav('/console'),side:1,before:more,say:'No wish to go through all settings? Here you copy a guide for an AI assistant you already use, and paste back what it writes.'},
  {at:'/settings#look',on:'.picks',say:'Tired of me? Choose another companion here. I won’t be offended.'},
  {at:'/settings#look',mood:'busy',say:'That’s it! One last thing: I can be wrong, also when I sound very sure. So check what matters. You can take this tour again: click your name at the bottom left.',yes:'Start'}];
 const K='llm_tour',cover=h('div',{id:'tour',role:'dialog','aria-modal':'true','aria-label':'Tour'}),hole=h('div',{class:'hole'}),card=h('div',{class:'bubble'});cover.append(hole,card);let i=+sessionStorage.getItem(K)||0,dir=1,busy=false;
 const here=s=>{const u=new URL(s.at,location.origin);return location.pathname===u.pathname&&(!u.hash||location.hash===u.hash)},seen=e=>{if(!e||!e.getClientRects().length)return false;const r=e.getBoundingClientRect();return r.width>0&&r.height>0},phone=()=>matchMedia('(max-width:820px)').matches;
 // is this step possible for this person? Known before the page is there, so the count is right
 const can=s=>s.on===nav('/messages')?!!me.talks:s.on===nav('/console')?!!me.cli:s.on==='#temp'?me.history==='choice':s.on==='#who'?!!me.data||me.role==='admin':s.on==='#attach'?me.media.documents||me.media.images:true,ALL=STEPS.filter(can);
 function end(){sessionStorage.removeItem(K);cover.remove();document.removeEventListener('keydown',key,true);removeEventListener('resize',place);$('side').classList.remove('open');LLM.put('/v1/me/tour',{done:true}).catch(()=>{})}
 function go(n){if(busy)return;dir=n<i?-1:1;if(n>=ALL.length)return end();i=Math.max(0,n);sessionStorage.setItem(K,String(i));show()}
 const key=e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();end()}else if(e.key==='ArrowRight'){e.preventDefault();go(i+1)}else if(e.key==='ArrowLeft'){e.preventDefault();go(i-1)}};
 let target=null;
 function place(){const W=innerWidth,H=innerHeight,m=12;if(target&&!seen(target))target=null;const r=target?target.getBoundingClientRect():null;cover.classList.toggle('free',!r);
  if(r){const x=Math.max(4,r.left-6),y=Math.max(4,r.top-6),w=Math.min(W-4,r.right+6)-x,hh=Math.min(H-4,r.bottom+6)-y;Object.assign(hole.style,{left:x+'px',top:y+'px',width:w+'px',height:hh+'px'});
   const b=card.getBoundingClientRect(),right=x+w+m+b.width<W,above=y-m-b.height>0,below=y+hh+m+b.height<H;let l,t;if(w<W*.4&&right){l=x+w+m;t=y+hh/2-b.height/2}else if(above){l=x+w/2-b.width/2;t=y-m-b.height}else if(below){l=x+w/2-b.width/2;t=y+hh+m}else{l=(W-b.width)/2;t=(H-b.height)/2}
   Object.assign(card.style,{left:Math.max(8,Math.min(W-b.width-8,l))+'px',top:Math.max(8,Math.min(H-b.height-8,t))+'px'})}else{const b=card.getBoundingClientRect();Object.assign(card.style,{left:(W-b.width)/2+'px',top:(H-b.height)/2+'px'})}}
 async function show(){const s=ALL[i];if(!here(s)){const u=new URL(s.at,location.origin);if(u.pathname===location.pathname)location.hash=u.hash;else{location.href=s.at;return}}
  busy=true;if(s.before)s.before();$('side').classList.toggle('open',!!s.side&&phone());target=null;if(s.on){for(let n=0;n<50;n++){target=document.querySelector(s.on);if(seen(target))break;target=null;await new Promise(r=>setTimeout(r,60))}busy=false;if(!target)return go(i+dir)}
  if(s.side&&phone())await new Promise(r=>setTimeout(r,220));if(target)target.scrollIntoView({block:'nearest'});busy=false;
  const next=h('button',{class:'primary',onclick:()=>go(i+1)},s.yes||'Next');card.replaceChildren(h('div',{class:'who'},mascot(target?56:84,s.mood||'idle')),h('div',{class:'say','aria-live':'polite'},h('p',null,s.say),h('div',{class:'row',style:'flex-wrap:nowrap'},h('span',{class:'dots','aria-label':`Step ${i+1} of ${ALL.length}`},ALL.map((_,n)=>h('i',{class:n===i?'on':n<i?'was':''}))),h('span',{class:'grow'}),i>0&&h('button',{class:'plain small',onclick:()=>go(i-1)},'Back'),i<ALL.length-1&&h('button',{class:'plain small',onclick:end},'Skip'),next)));
  if(!cover.isConnected){document.body.append(cover);document.addEventListener('keydown',key,true);addEventListener('resize',place)}place();next.focus({preventScroll:true})}
 show()})();
