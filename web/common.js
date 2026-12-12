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
