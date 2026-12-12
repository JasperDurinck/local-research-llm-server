// End-to-end UI check with a headless Chromium over the DevTools protocol (no npm packages; Node >= 22).
//   node bench/ui_test.mjs <path-to-chromium-or-headless_shell> [outdir]
// Starts with the model unloaded: signs in, sends a chat message (cold start: "loading model…"), waits for the
// streamed answer, tries stop, keep-alive and Unload, opens the dashboard, saves screenshots, and fails on any
// JS console error.
import {spawn} from 'node:child_process'; import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const [bin, out = '.'] = process.argv.slice(2); const PORT = 9333, BASE = 'http://127.0.0.1:8080';
const key = fs.readFileSync(path.join(os.homedir(), '.config/local-llm/key'), 'utf8').trim();
const prof = fs.mkdtempSync(path.join(out, '.profile-'));
const ch = spawn(bin, ['--headless', '--no-sandbox', '--disable-gpu', `--remote-debugging-port=${PORT}`, `--user-data-dir=${prof}`, '--window-size=1280,860', 'about:blank'], {stdio: 'ignore'});
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws, id = 0; const pend = new Map(), errors = [];
async function connect() { for (let i = 0; i < 50; i++) { try { const t = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); const p = t.find(x => x.type === 'page'); ws = new WebSocket(p.webSocketDebuggerUrl); await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no }); return } catch (e) { await sleep(200) } } throw new Error('no chromium') }
const send = (method, params = {}) => new Promise(ok => { const i = ++id; pend.set(i, ok); ws.send(JSON.stringify({id: i, method, params})) });
const ev = async expr => { const r = await send('Runtime.evaluate', {expression: expr, awaitPromise: true, returnByValue: true}); if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 300)); return r.result.value };
const shot = async name => { const r = await send('Page.captureScreenshot', {format: 'png'}); fs.writeFileSync(path.join(out, name), Buffer.from(r.data, 'base64')) };
const waitFor = async (expr, ms, what) => { const t = Date.now(); while (Date.now() - t < ms) { if (await ev(expr)) return; await sleep(500) } throw new Error('timeout: ' + what) };
let ok = false;
try {
  await connect();
  ws.onmessage = m => { const j = JSON.parse(m.data); if (j.id && pend.has(j.id)) { pend.get(j.id)(j.result || j.error); pend.delete(j.id) }
    if (j.method === 'Runtime.exceptionThrown') errors.push(j.params.exceptionDetails.exception?.description || j.params.exceptionDetails.text);
    if (j.method === 'Runtime.consoleAPICalled' && j.params.type === 'error') errors.push(j.params.args.map(a => a.value).join(' ')) };
  await send('Runtime.enable'); await send('Page.enable');
  await send('Page.navigate', {url: BASE + '/chat'}); await waitFor(`!!document.getElementById('login')`, 8000, 'login page');
  await shot('ui_login.png'); console.log('login overlay shown without key: ok');
  await ev(`(()=>{document.getElementById('lk').value='wrong';document.querySelector('#login form').requestSubmit()})()`);
  await waitFor(`document.getElementById('lerr').textContent.includes('rejected')`, 8000, 'wrong key rejected'); console.log('wrong key rejected: ok');
  await ev(`(()=>{document.getElementById('lk').value=${JSON.stringify(key)};document.querySelector('#login form').requestSubmit()})()`);
  await sleep(1500); await waitFor(`!document.getElementById('login') && document.getElementById('model').options.length>0`, 15000, 'signed in + model list');
  console.log('signed in; models:', await ev(`[...document.getElementById('model').options].map(o=>o.value).join(', ')`));
  await ev(`fetch('/admin/unload',{method:'POST',headers:LLM.headers(),body:'{"force":true}'}).then(r=>r.status)`);
  await waitFor(`document.getElementById('st_text').textContent.includes('model off')`, 10000, 'state off shown');
  console.log('state line when off:', await ev(`document.getElementById('st_text').textContent`));
  await ev(`(()=>{document.getElementById('maxtok').value=160;document.getElementById('temp').value=0;document.getElementById('q').value='Give a 3-item markdown bullet list of antibiotic classes, then a one-line Python snippet in a fenced code block that prints "ok".';document.getElementById('send').click()})()`);
  await waitFor(`[...document.querySelectorAll('.msg.assistant')].pop().querySelector('.stats').textContent.includes('loading model')`, 10000, 'loading model shown in the answer');
  await waitFor(`document.getElementById('st_text').textContent.includes('loading model')`, 10000, 'loading model shown in the state line');
  console.log('cold start shows:', await ev(`[...document.querySelectorAll('.msg.assistant')].pop().querySelector('.stats').textContent`), '|', await ev(`document.getElementById('st_text').textContent`));
  await shot('ui_chat_loading.png');
  await waitFor(`!document.getElementById('send').disabled`, 240000, 'answer finished');
  const a = await ev(`(()=>{const m=[...document.querySelectorAll('.msg.assistant')].pop();return {li:m.querySelectorAll('li').length,code:m.querySelectorAll('.codeblock').length,stats:m.querySelector('.stats').textContent,err:m.querySelector('.errbox').textContent,convs:document.querySelectorAll('.conv').length,title:document.querySelector('.conv .t').textContent}})()`);
  console.log('answer rendered:', JSON.stringify(a)); 
  if (a.err || !a.li || !/tok\/s/.test(a.stats)) throw new Error('chat answer not rendered as expected');
  // stop button: start a long answer and abort it
  await ev(`(()=>{document.getElementById('maxtok').value=800;document.getElementById('q').value='Count from 1 to 200, one number per line.';document.getElementById('send').click()})()`);
  await waitFor(`[...document.querySelectorAll('.msg.assistant')].pop().querySelector('.body').textContent.length>5`, 120000, 'second answer started');
  await ev(`document.getElementById('stop').click()`); await waitFor(`!document.getElementById('send').disabled`, 8000, 'stopped');
  console.log('stop button:', await ev(`[...document.querySelectorAll('.msg.assistant')].pop().querySelector('.stats').textContent`));
  await waitFor(`/ready .* unloads in/.test(document.getElementById('st_text').textContent)`, 8000, 'ready + unload countdown');
  console.log('state line when ready:', await ev(`document.getElementById('st_text').textContent`));
  await ev(`(()=>{const k=document.getElementById('st_keep');k.value='30';k.dispatchEvent(new Event('change'))})()`);
  await waitFor(`document.getElementById('st_text').textContent.includes('kept loaded for')`, 8000, 'keep-alive 30 min shown');
  console.log('keep-alive selector:', await ev(`document.getElementById('st_text').textContent`)); await shot('ui_chat.png');
  await ev(`(()=>{const k=document.getElementById('st_keep');k.value='0';k.dispatchEvent(new Event('change'))})()`);
  await waitFor(`!document.getElementById('st_text').textContent.includes('kept loaded')`, 8000, 'keep-alive off'); await send('Page.navigate', {url: BASE + '/chat'}); await sleep(2500);
  console.log('after reload, messages restored from localStorage:', await ev(`document.querySelectorAll('.msg').length`));
  await send('Page.navigate', {url: BASE + '/dashboard'}); await sleep(5000);
  const d = await ev(`({tiles:document.querySelectorAll('.tile').length,cores:document.querySelectorAll('.core').length,rows:document.querySelectorAll('#hist tbody tr').length,state:document.getElementById('state').textContent,tile:[...document.querySelectorAll('.tile')].map(t=>t.innerText.replace(/\\n/g,' ')).join(' | ')})`);
  console.log('dashboard:', JSON.stringify(d)); await shot('ui_dashboard.png');
  if (d.tiles < 9 || d.cores !== 8 || !d.rows || !/ready/.test(d.tile)) throw new Error('dashboard incomplete');
  await ev(`document.getElementById('st_unload').click()`);
  await waitFor(`document.getElementById('st_text').textContent.includes('model off') && /off/.test(document.querySelector('.tile .v').textContent)`, 15000, 'Unload button -> off on the dashboard');
  console.log('Unload button:', await ev(`document.getElementById('st_text').textContent`)); await shot('ui_dashboard_off.png');
  await ev(`document.getElementById('st_load').click()`);
  await waitFor(`/ ready /.test(document.getElementById('st_text').textContent)`, 60000, 'Load button -> ready');
  console.log('Load button:', await ev(`document.getElementById('st_text').textContent`));
  await ev(`document.getElementById('st_unload').click()`); await waitFor(`document.getElementById('st_text').textContent.includes('model off')`, 15000, 'unloaded at the end');
  if (errors.length) throw new Error('console errors: ' + errors.join(' || '));
  ok = true; console.log('UI TEST OK');
} catch (e) { console.error('UI TEST FAILED:', e.message, errors) }
finally { ch.kill('SIGKILL'); await sleep(800);   // the profile holds the API key in localStorage: always remove it
  fs.rmSync(prof, {recursive: true, force: true, maxRetries: 10, retryDelay: 300}); process.exit(ok ? 0 : 1) }
