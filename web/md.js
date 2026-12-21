// Minimal, dependency-free Markdown -> HTML for chat answers.
// Safe by construction: all input is HTML-escaped first; only the tags below are ever emitted,
// and links are limited to http(s). Supports fenced code, inline code, headings, bold/italic,
// lists, blockquotes, tables, rules and links.
(function(){
const esc=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
function inline(s){
  const codes=[]; s=s.replace(/(`+)([^`\n]+)\1/g,(m,q,c)=>{codes.push(c);return '\u0001'+(codes.length-1)+'\u0001'});
  s=s.replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>').replace(/__([^_\n]+)__/g,'<strong>$1</strong>')
     .replace(/(^|[^*\w])\*([^*\s][^*\n]*?)\*(?!\w)/g,'$1<em>$2</em>')
     .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,'<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  return s.replace(/\u0001(\d+)\u0001/g,(m,i)=>'<code>'+codes[+i]+'</code>');
}
function blocks(src){
  const L=esc(src).split('\n'); let out='',para=[],i=0;
  const flush=()=>{if(para.length){out+='<p>'+inline(para.join('<br>'))+'</p>';para=[]}};
  const cells=l=>l.trim().replace(/^\||\|$/g,'').split('|').map(c=>c.trim());
  while(i<L.length){const l=L[i]; let m;
    if(!l.trim()){flush();i++;continue}
    if(m=l.match(/^(#{1,6})\s+(.*)$/)){flush();const h=Math.min(6,m[1].length+1);out+=`<h${h}>${inline(m[2])}</h${h}>`;i++;continue}
    if(/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(l)){flush();out+='<hr>';i++;continue}
    if(l.includes('|')&&i+1<L.length&&/^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(L[i+1])){flush();
      let t='<table><thead><tr>'+cells(l).map(c=>'<th>'+inline(c)+'</th>').join('')+'</tr></thead><tbody>';i+=2;
      while(i<L.length&&L[i].includes('|')&&L[i].trim()){t+='<tr>'+cells(L[i]).map(c=>'<td>'+inline(c)+'</td>').join('')+'</tr>';i++}
      out+=t+'</tbody></table>';continue}
    if(/^\s*([-*+]|\d+[.)])\s+/.test(l)){flush();const ord=/^\s*\d/.test(l);const n=ord&&parseInt(l);let t=ord?(n>1?`<ol start="${n}">`:'<ol>'):'<ul>';
      while(i<L.length&&(/^\s*([-*+]|\d+[.)])\s+/.test(L[i])||(/^\s{2,}\S/.test(L[i])&&L[i].trim()))){
        if(/^\s*([-*+]|\d+[.)])\s+/.test(L[i]))t+='<li>'+inline(L[i].replace(/^\s*([-*+]|\d+[.)])\s+/,''));else t+='<br>'+inline(L[i].trim());i++}
      out+=t+(ord?'</ol>':'</ul>');continue}
    if(/^&gt;\s?/.test(l)){flush();let q=[];while(i<L.length&&/^&gt;\s?/.test(L[i])){q.push(L[i].replace(/^&gt;\s?/,''));i++}
      out+='<blockquote>'+inline(q.join('<br>'))+'</blockquote>';continue}
    para.push(l);i++}
  flush();return out;
}
// ---------- code ----------
// Colours for code: comments, strings, numbers and keywords. The text is cut into pieces first and every piece is escaped.
const KW={py:'and as assert async await break class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return try while with yield None True False self',
 js:'async await break case catch class const continue default delete do else export extends finally for from function if import in instanceof interface let new null of return static super switch this throw true false try type typeof undefined var void while yield',
 c:'auto bool break case catch char class const constexpr continue default delete do double else enum extern final float fn for func go if impl import include int interface let long loop match mod mut namespace new nil null nullptr package private protected pub public return short signed sizeof static string struct super switch template this throw true false try type typedef union unsigned use using var virtual void while',
 sh:'case do done elif else esac exit export fi for function if in local return set then while cd echo sudo source',
 r:'break else for function if in library next repeat return while TRUE FALSE NULL NA Inf NaN',
 sql:'add all alter and as asc between by case create delete desc distinct drop else end exists from full group having in index inner insert into is join key left like limit not null on or order outer primary right select set table then union unique update values view when where with',
 data:'true false null yes no on off'},
 LANG={python:'py',py:'py',python3:'py',ipython:'py',javascript:'js',js:'js',jsx:'js',ts:'js',tsx:'js',typescript:'js',c:'c',h:'c',cpp:'c','c++':'c',cs:'c','c#':'c',csharp:'c',java:'c',kotlin:'c',go:'c',rust:'c',rs:'c',swift:'c',php:'c',
 bash:'sh',sh:'sh',shell:'sh',zsh:'sh',console:'sh',dockerfile:'sh',makefile:'sh',r:'r',sql:'sql',sqlite:'sql',postgresql:'sql',json:'data',yaml:'data',yml:'data',toml:'data',ini:'data'},
 COM={py:'#[^\\n]*',sh:'(?<![^\\s;])#[^\\n]*',r:'#[^\\n]*',data:'(?<![^\\s])#[^\\n]*',js:'//[^\\n]*|/\\*[\\s\\S]*?(?:\\*/|$)',c:'//[^\\n]*|/\\*[\\s\\S]*?(?:\\*/|$)',sql:'--[^\\n]*|/\\*[\\s\\S]*?(?:\\*/|$)'},RE={};
for(const k in KW)RE[k]=[new RegExp(`(${COM[k]})|(${k==='py'?`"{3}[\\s\\S]*?(?:"{3}|$)|'{3}[\\s\\S]*?(?:'{3}|$)|`:''}"(?:\\\\.|[^"\\\\\\n])*"?|'(?:\\\\.|[^'\\\\\\n])*'?${k==='js'?'|`(?:\\\\[\\s\\S]|[^`\\\\])*`?':''})|(\\b(?:0x[\\da-f]+|\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?)\\b)|([A-Za-z_]\\w*)`,'gi'),new Set(KW[k].split(' '))];
function colour(code,lang){const k=lang.toLowerCase(),g=Object.hasOwn(LANG,k)&&LANG[k];if(!g)return esc(code);const [re,kw]=RE[g];let out='',at=0;const put=(c,s)=>`<span class="${c}">${esc(s)}</span>`;
  for(const m of code.matchAll(re)){out+=esc(code.slice(at,m.index));at=m.index+m[0].length;out+=m[1]?put('hc',m[0]):m[2]?put('hs',m[0]):m[3]?put('hn',m[0]):kw.has(g==='sql'?m[0].toLowerCase():m[0])?put('hk',m[0]):esc(m[0])}
  return out+esc(code.slice(at))}
// Cuts a text into [{text}] and [{code, lang}]. A block starts with a line of at least three ` or ~ and ends with such a line, at least as long;
// without an end (an answer that is still being written) it goes on to the last line.
function parts(src){const out=[];let text=[],b=null;const put=()=>{if(text.length)out.push({text:text.join('\n')});text=[]};
  for(const l of src.split('\n')){
    if(b){const e=l.match(/^\s*(`{3,}|~{3,})\s*$/);if(e&&e[1][0]===b.f[0]&&e[1].length>=b.f.length){out.push({code:b.l.join('\n'),lang:b.lang});b=null}else b.l.push(l.startsWith(b.pad)?l.slice(b.pad.length):l);continue}
    const m=l.match(/^(\s*)(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$/);if(m){put();b={pad:m[1],f:m[2],lang:m[3],l:[]}}else text.push(l)}
  put();if(b)out.push({code:b.l.join('\n'),lang:b.lang,open:true});return out}
const box=p=>`<div class="codeblock"><div class="codehead"><span>${esc(p.lang||'code')}</span><button class="copy">copy</button></div><pre><code>${colour(p.code,p.lang)}</code></pre></div>`;
window.renderMarkdown=src=>parts(src).map(p=>p.code===undefined?blocks(p.text):box(p)).join('');
// what people write: only code is formatted, the rest stays exactly as typed
window.renderTyped=src=>parts(src).map(p=>p.code===undefined?esc(p.text).replace(/`([^`\n]+)`/g,'<code>$1</code>'):box(p)).join('');
window.inCode=src=>!!(parts(src).at(-1)||{}).open;
document.addEventListener('click',e=>{if(e.target.classList&&e.target.classList.contains('copy')){
  const c=e.target.closest('.codeblock').querySelector('code').textContent;
  const done=()=>{e.target.textContent='copied';setTimeout(()=>e.target.textContent='copy',1200)},old=()=>{const x=document.createElement('textarea');x.value=c;document.body.append(x);x.select();if(document.execCommand('copy'))done();x.remove()}; // old: pages without HTTPS
  navigator.clipboard?navigator.clipboard.writeText(c).then(done,old):old()}});
})();
