(async()=>{const q=new URLSearchParams(location.search),nx=q.get('next')||'/',next=/^\/(?![\/\\])/.test(nx)?nx:'/',box=$('box');let o={registration:false,sso:null,has_admin:true};
 try{o=await (await fetch('/v1/login/options')).json()}catch(e){}
 const err=h('p',{class:'bad',role:'alert'}),f=(l,p)=>h('label',null,l,h('input',p));
 const send=async(path,body)=>{const r=await fetch(path,{method:'POST',headers:LLM.headers(),body:JSON.stringify(body)}),j=await r.json().catch(()=>({}));if(!r.ok)throw new Error((j.error&&j.error.message)||'error '+r.status);return j};
 const form=(title,text,fields,label,go,links)=>{err.textContent='';const b=h('button',{class:'primary full'},label);
  box.replaceChildren(h('h1',null,title),h('p',{class:'muted'},text),h('form',{onsubmit:async e=>{e.preventDefault();b.disabled=true;err.textContent='';try{await go(Object.fromEntries(new FormData(e.target)))}catch(x){err.textContent=x.message;b.disabled=false}}},fields,b),err,h('div',{class:'row smalltext'},links));const i=box.querySelector('input');i&&i.focus()};
 const link=(t,fn)=>h('button',{class:'plain small',type:'button',onclick:fn},t);
 const signIn=()=>form('Sign in','Language models on your own machine.',[o.sso&&h('a',{href:'/sso/login',class:'full'},h('button',{type:'button',class:'full',onclick:()=>{location.href='/sso/login'}},'Continue with '+o.sso)),o.sso&&h('p',{class:'muted smalltext'},'or'),
   f('Name',{name:'name',autocomplete:'username',required:true}),f('Password',{name:'password',type:'password',autocomplete:'current-password',required:true})],'Sign in',async d=>{await send('/v1/login',d);location.href=next},
   [link('Use an API key',withKey),o.registration&&link('Create an account',()=>register(false)),!o.has_admin&&link('First start: create the admin',()=>register(true))]);
 const withKey=()=>form('Sign in with a key','An API key, or the master key of the server.',[f('Key',{name:'key',type:'password',autocomplete:'off',required:true})],'Sign in',async d=>{await send('/v1/login',d);location.href=next},[link('Back',signIn)]);
 const register=admin=>form(admin?'Create the admin account':'Create an account',admin?'Use the master key: LLM_MASTER_KEY in .env, or ~/.config/local-llm/key on the server.':'You need the registration token from your admin.',
   [f('Name',{name:'name',autocomplete:'username',required:true,pattern:'[a-z0-9][a-z0-9_.\\-]{1,39}',title:'2-40 characters: a-z 0-9 _ . -'}),f('Email (optional)',{name:'email',type:'email',autocomplete:'email'}),f('Password (at least 10 characters)',{name:'password',type:'password',minlength:'10',autocomplete:'new-password',required:true}),f(admin?'Master key':'Registration token',{name:'token',type:'password',autocomplete:'off',required:true})],
   'Create account',async d=>{await send('/v1/register',d);await send('/v1/login',{name:d.name,password:d.password});location.href='/'},[link('Back',signIn)]);
 signIn();if(q.get('error'))err.textContent='Sign-on failed: '+q.get('error')})();
