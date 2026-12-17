// Shared by chat and dashboard: API key handling (browser localStorage) and a login overlay.
const LLM={
  key:()=>localStorage.getItem('llm_key')||'',
  headers:()=>({'Authorization':'Bearer '+LLM.key(),'Content-Type':'application/json'}),
  async api(path,opt={}){const r=await fetch(path,{...opt,headers:{...LLM.headers(),...(opt.headers||{})}});
    if(r.status===401){LLM.login('The key was rejected.');throw new Error('unauthorized')} return r},
  logout(){localStorage.removeItem('llm_key');LLM.login()},
  login(msg){ if(document.getElementById('login'))return;
    const d=document.createElement('div');d.id='login';
    d.innerHTML=`<form class="card"><h2>local-llm</h2><p class="muted">Enter the API key. On the server it is in <code>~/.config/local-llm/key</code>. It is stored in this browser only.</p>
      <input type="password" id="lk" placeholder="API key" autocomplete="current-password" autofocus><button class="primary">Sign in</button><p class="err small" id="lerr"></p></form>`;
    document.body.append(d); d.querySelector('#lerr').textContent=msg||'';
    d.querySelector('form').onsubmit=async e=>{e.preventDefault();const k=d.querySelector('#lk').value.trim();
      const r=await fetch('/v1/models',{headers:{'Authorization':'Bearer '+k}}).catch(()=>null);
      if(r&&r.status!==401){localStorage.setItem('llm_key',k);location.reload()}
      else d.querySelector('#lerr').textContent=r?'That key was rejected.':'Gateway unreachable.'}},
  async ensure(){ if(!LLM.key()){LLM.login();return false}
    const r=await fetch('/stats?seconds=1',{headers:LLM.headers()}).catch(()=>null);
    if(r&&r.status===401){LLM.login('The stored key was rejected.');return false} return true }
};

// ---- on-demand model state: status text, Load / Unload buttons, keep-alive selector (chat + dashboard) ----
LLM.state=null;
LLM.mmss=s=>{s=Math.max(0,Math.round(s));return s>=3600?Math.floor(s/3600)+' h '+Math.floor(s%3600/60)+' min':Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
LLM.stateText=s=>{ if(!s)return 'gateway unreachable';
  const ka=s.keep_alive.mode==='until_changed'?' · kept loaded until changed':s.keep_alive.mode==='timed'?' · kept loaded for '+LLM.mmss(s.keep_alive.remaining_s):'';
  if(s.state==='off')return 'model off (loads on the first request)'+(s.keep_alive.mode!=='off'?ka:'');
  if(s.state==='starting')return 'loading model '+(s.model||'')+'…';
  let t=s.model+' ready · '+s.rss_backend_gb.toFixed(1)+' GB';
  if(s.inflight)t+=' · '+s.inflight+' request'+(s.inflight>1?'s':'')+' in flight';
  else if(s.unload_in_s!=null&&s.keep_alive.mode==='off')t+=' · unloads in '+LLM.mmss(s.unload_in_s);
  else if(s.idle_unload_min===0)t+=' · auto-unload disabled';
  const other=(s.loaded||[]).filter(m=>m.model!==s.model).map(m=>m.model+' '+m.state);
  if(other.length)t+=' · also loaded: '+other.join(', ');
  return t+ka};
LLM.mountControls=function(el,getModel){
  el.innerHTML=`<span class="dot" id="st_dot"></span><span id="st_text" class="small"></span>
   <button id="st_load" class="small">Load</button><button id="st_unload" class="small">Unload</button>
   <select id="st_keep" class="small" title="Keep-alive: hold the model in memory regardless of the idle timeout">
    <option value="0">Keep-alive: off (idle rule)</option><option value="30">Keep loaded 30 min</option>
    <option value="120">Keep loaded 2 h</option><option value="-1">Keep loaded until changed</option><option value="timed" hidden>Keep loaded (timed)</option></select>
   <div class="mlist" id="st_models" title="Every loaded model, each with its own unload and keep-alive"></div>`;
  const post=async(path,body)=>{try{const r=await LLM.api(path,{method:'POST',body:JSON.stringify(body||{})});const j=await r.json();
    if(!r.ok)alert((j.error&&j.error.message)||JSON.stringify(j));}catch(e){if(e.message!=='unauthorized')alert(e.message)} LLM.pollState()};
  el.querySelector('#st_load').onclick=()=>{const m=getModel&&getModel();LLM.state&&(LLM.state.state='starting');LLM.paintState();post('/admin/load',m?{model:m}:{})};
  el.querySelector('#st_unload').onclick=()=>{const s=LLM.state,busy=s?(s.loaded||[]).reduce((n,m)=>n+(m.inflight||0),0):0;
    if(busy&&!confirm(busy+' request(s) in flight will be cancelled. Unload all models?'))return; post('/admin/unload')};
  // per-model rows: delegated handlers, so the rows can be redrawn every poll
  const ml=el.querySelector('#st_models');
  ml.onclick=e=>{const b=e.target.closest('button[data-unload]');if(!b)return;const name=b.dataset.unload;
    const m=(LLM.state&&LLM.state.loaded||[]).find(x=>x.model===name);
    if(m&&m.inflight&&!confirm(name+' has '+m.inflight+' request(s) in flight; they will be cancelled. Unload it?'))return;
    b.disabled=true; post('/admin/unload',{model:name})};
  ml.onchange=e=>{const t=e.target;if(t.dataset.keep&&t.value!=='timed')post('/admin/keepalive',{model:t.dataset.keep,minutes:+t.value})};
  el.querySelector('#st_keep').onchange=e=>{if(e.target.value!=='timed')post('/admin/keepalive',{minutes:+e.target.value})};
  LLM.pollState(); setInterval(LLM.pollState,2000)};
LLM.paintState=function(){const s=LLM.state,q=id=>document.getElementById(id); if(!q('st_text'))return;
  q('st_text').textContent=LLM.stateText(s);
  q('st_dot').style.background=!s?'var(--bad)':s.state==='ready'?'var(--good)':s.state==='starting'?'var(--s2)':'var(--idle)';
  q('st_load').disabled=!s||s.state==='starting'; q('st_unload').disabled=!s||s.state!=='ready';
  const L=s?(s.loaded||[]):[], ml=q('st_models');
  q('st_unload').textContent=L.length>1?'Unload all':'Unload';
  if(ml&&!(document.activeElement&&ml.contains(document.activeElement)&&document.activeElement.tagName==='SELECT')){
    const opt=(v,t,sel)=>`<option value="${v}"${sel?' selected':''}${v==='timed'?' hidden':''}>${t}</option>`;
    ml.innerHTML=L.map(m=>{const k=m.keep_alive||{mode:'off'};
      const info=m.state!=='ready'?m.state+'…':[(m.rss_gb!=null?m.rss_gb.toFixed(1)+' GB':null),
        m.inflight?m.inflight+' in flight':k.mode==='until_changed'?'kept until changed':k.mode==='timed'?'kept '+LLM.mmss(k.remaining_s):m.unload_in_s!=null?'unloads in '+LLM.mmss(m.unload_in_s):null,
        (s.turn&&s.turn.model===m.model&&s.turn.running)?'computing':null].filter(Boolean).join(' · ');
      const kv=k.mode==='until_changed'?'-1':k.mode==='timed'?'timed':'0';
      return `<div class="mrow"><span class="dot" style="background:${m.state==='ready'?'var(--good)':'var(--s2)'}"></span><span class="mn">${m.model}</span><span class="mi">${info}</span>
        <select class="small" data-keep="${m.model}">${opt('0','Keep-alive: off',kv==='0')+opt('30','Keep 30 min',false)+opt('120','Keep 2 h',false)+opt('-1','Keep until changed',kv==='-1')+opt('timed','Kept (timed)',kv==='timed')}</select>
        <button class="small" data-unload="${m.model}"${m.state!=='ready'?' disabled':''}>Unload</button></div>`}).join('')}
  if(s&&document.activeElement!==q('st_keep'))q('st_keep').value=s.keep_alive.mode==='until_changed'?'-1':s.keep_alive.mode==='timed'?'timed':'0';
  LLM.onState&&LLM.onState(s)};
LLM.pollState=async function(){try{LLM.state=await (await LLM.api('/admin/state')).json()}catch(e){LLM.state=null} LLM.paintState()};
