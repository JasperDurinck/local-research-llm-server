// Minimal, dependency-free Markdown -> HTML for chat answers.
// Safe by construction: all input is HTML-escaped first; only the tags below are ever emitted,
// and links are limited to http(s). Supports fenced code, inline code, headings, bold/italic,
// lists, blockquotes, tables, rules and links. No syntax highlighting.
(function(){
const esc=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
function inline(s){
  const codes=[]; s=s.replace(/`([^`\n]+)`/g,(m,c)=>{codes.push(c);return '\u0001'+(codes.length-1)+'\u0001'});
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
    if(/^\s*([-*+]|\d+[.)])\s+/.test(l)){flush();const ord=/^\s*\d/.test(l);let t=ord?'<ol>':'<ul>';
      while(i<L.length&&(/^\s*([-*+]|\d+[.)])\s+/.test(L[i])||(/^\s{2,}\S/.test(L[i])&&L[i].trim()))){
        if(/^\s*([-*+]|\d+[.)])\s+/.test(L[i]))t+='<li>'+inline(L[i].replace(/^\s*([-*+]|\d+[.)])\s+/,''));else t+='<br>'+inline(L[i].trim());i++}
      out+=t+(ord?'</ol>':'</ul>');continue}
    if(/^&gt;\s?/.test(l)){flush();let q=[];while(i<L.length&&/^&gt;\s?/.test(L[i])){q.push(L[i].replace(/^&gt;\s?/,''));i++}
      out+='<blockquote>'+inline(q.join('<br>'))+'</blockquote>';continue}
    para.push(l);i++}
  flush();return out;
}
window.renderMarkdown=function(src){
  let out='',last=0; const re=/```([\w+#.-]*)[^\n]*\n([\s\S]*?)(?:\n?```|$)/g; let m;
  while((m=re.exec(src))){out+=blocks(src.slice(last,m.index));
    out+=`<div class="codeblock"><div class="codehead"><span>${esc(m[1]||'code')}</span><button class="copy">copy</button></div><pre><code>${esc(m[2])}</code></pre></div>`;
    last=re.lastIndex; if(m[0].length===0)break}
  return out+blocks(src.slice(last));
};
document.addEventListener('click',e=>{if(e.target.classList&&e.target.classList.contains('copy')){
  const c=e.target.closest('.codeblock').querySelector('code').textContent;
  navigator.clipboard&&navigator.clipboard.writeText(c).then(()=>{e.target.textContent='copied';setTimeout(()=>e.target.textContent='copy',1200)})}});
})();
