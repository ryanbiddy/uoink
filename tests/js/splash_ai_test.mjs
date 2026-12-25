import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';
import {parseHTML} from './mini_dom.mjs';

const html = readFileSync(new URL('../../assets/splash/index.html', import.meta.url), 'utf8');
const [body, script] = html.split('<body>')[1].split('<script>');
const tick = () => new Promise(resolve => setImmediate(resolve));
const clients = [
  ['vscode', 'VS Code'], ['cursor', 'Cursor'], ['claude-code', 'Claude Code'],
  ['codex', 'ChatGPT'], ['claude-desktop', 'Claude Desktop']
].map(([name, label]) => ({name, label, installed:true, connected:false, running:true, can_restart:true}));

async function screen(agents = clients, result = 'opened', markerFails = false) {
  const dom = parseHTML(body);
  const nodes = dom._descendants([]);
  const byId = new Map(), calls = [], clipboard = [], opened = [], timers = [];
  const handlers = new Map();
  for (const node of nodes) {
    const id = node.getAttribute('id');
    if (id) byId.set(id, node);
    Object.defineProperty(node, 'textContent', {value:node.textContent, writable:true});
    Object.defineProperty(node, 'classList', {value:{toggle(){},add(){},remove(){}}});
    node.hidden = node.getAttribute('hidden') !== null;
    node.addEventListener = (name, fn) => handlers.set(id + '/' + name, fn);
    node.setAttribute = (key, value) => node.attributes[key] = value;
    node.removeAttribute = key => delete node.attributes[key];
    node.focus = () => {};
    node.querySelector = selector => node.children.find(el => selector === '.num' || el.tagName === 'H1');
  }
  const el = id => byId.get(id);
  const doc = {getElementById:el, querySelector:() => ({}), addEventListener(){}};
  const win = {addEventListener(){},setTimeout:(fn,ms) => timers.push([fn,ms]),clearTimeout(){},
    pywebview:{api:{open_url:value => opened.push(value)}}};
  const data = {extension:{seen:true}, saves:{count:1,latest:{title:'Field notes'}}, ai:{seen:[],detected:{agents}}};
  const context = vm.createContext({window:win,document:doc,location:{search:''},URLSearchParams,
    navigator:{clipboard:{writeText:value=>clipboard.push(value)}},
    fetch:async (path,init) => {
      calls.push([path, init.body && JSON.parse(init.body)]);
      if (markerFails && path === '/setup/progress') return {ok:false, status:503, json:async()=>({error:'disk full'})};
      const value = path === '/setup/status' ? data : path === '/setup/options' ?
        {extension:{sentinel_exists:!markerFails},install_links:{cursor:'cursor://fixture',vscode:'vscode:mcp/install?fixture'}} :
        path === '/token' ? {token:'fixture'} : path.startsWith('/agents/restart/') ? {state:result} : {ok:true};
      return {ok:true,json:async()=>structuredClone(value)};
    }});
  vm.runInContext(script.split('</script>')[0], context);
  await tick();
  async function click(node) {
    if (typeof node === 'string') node = el(node);
    handlers.get('splash/click')({target:{closest:()=>node},preventDefault(){}});
    await tick();
  }
  return {el, nodes, calls, opened, data, clipboard, click, poll:async()=>{await timers.shift()[0]();await tick();}};
}

test('only installed setup apps appear in the specified order, with a settings link', async () => {
  const s = await screen([...clients, {name:'cline',label:'Cline',installed:true}]);
  const rows = s.nodes.filter(el=>el.attributes.class === 'app-row' && !el.hidden);
  assert.deepEqual(rows.map(row=>row.children[0].textContent), ['Claude Desktop','ChatGPT','Claude Code','Cursor','VS Code']);
  assert.equal(s.nodes.find(el=>el.dataset.act==='more').attributes.href, '/dashboard#connect-ai');
  const single = await screen([{...clients[3]}, {...clients[4],installed:false}]);
  assert.equal(single.el('row-claude-desktop').hidden,true);
  assert.equal(single.el('row-codex').hidden,false);
});

test('connect and restart wait for the chosen app before offering the first question', async () => {
  const s = await screen();
  await s.click('connect-codex');
  assert.equal(s.el('restart').textContent,'Quit and reopen ChatGPT to finish.');
  assert.equal(s.el('restartApp').textContent,'Restart ChatGPT for me');
  assert.deepEqual(s.calls.filter(([p])=>p.startsWith('/agents/')), [['/agents/connect/codex',{}]]);
  assert.equal(s.el('prompt').hidden,true);
  await s.click('restartApp');
  assert.deepEqual(s.calls.at(-1), ['/agents/restart/codex',{action:'restart'}]);
  s.data.ai.seen=[{name:'cursor',label:'Cursor'}, {name:'codex-mcp-client',label:'Codex'}]; await s.poll();
  assert.equal(s.el('finish').hidden,true);
  assert.equal(s.calls.some(([p,b])=>p==='/setup/progress' && b.action==='finish'),false);
  s.data.ai.seen.push({name:'chatgpt',label:'ChatGPT'}); await s.poll();
  assert.equal(s.el('aiTitle').textContent,'ChatGPT reached Uoink');
  assert.equal(s.el('prompt').hidden,false);
  await s.click(s.nodes.find(el=>el.dataset.act==='question'));
  assert.match(s.clipboard[0], /Field notes/);
  assert.equal(s.el('allow').textContent,'When ChatGPT asks to use Uoink, choose Always allow.');
});

test('a failed Open keeps manual instructions and the receipt pending', async () => {
  const s=await screen([{...clients[4],connected:true,running:false}], 'failed');
  assert.equal(s.el('restart').textContent,'Open Claude Desktop to finish.');
  assert.equal(s.el('restartApp').textContent,'Open Claude Desktop');
  await s.click('restartApp');
  assert.deepEqual(s.calls.at(-1), ['/agents/restart/claude-desktop',{action:'open'}]);
  assert.match(s.el('feedback').textContent,/open it yourself/);
  assert.equal(s.el('prompt').hidden,true);
});

test('web and phone fallback stays visible on an empty machine', async () => {
  const s=await screen([]);
  assert.ok(s.nodes.filter(n=>n.attributes.class==='app-row').every(n=>n.hidden));
  assert.match(s.el('ai').textContent,/claude\.ai, chatgpt\.com or a phone/);
  assert.match(s.el('ai').textContent,/Open a save in the dashboard, choose Copy as Markdown/);
});

test('both editors use their install links', async () => {
  for(const client of ['cursor','vscode']){
    const s=await screen();
    await s.click('connect-'+client);
    assert.ok(s.opened[0].startsWith(client+':'));
    assert.ok(!s.calls.some(([p])=>p.startsWith('/agents/connect')));
    const app = s.data.ai.detected.agents.find(a=>a.name===client);
    assert.match(s.el('restart').textContent, new RegExp('Confirm the install in '+app.label));
    assert.equal(s.el('restartApp').hidden, true);
    s.data.ai.detected.agents = clients.map(a=>({...a,connected:a.name===client}));
    await s.poll();
    assert.equal(s.el('restartApp').hidden, false);
    assert.equal(s.el('finish').hidden,true);
  }
});

test('receipt marker failures preserve live extension and AI evidence', async () => {
  const s = await screen(clients, 'opened', true);
  assert.equal(s.el('ai').hidden, false);
  s.data.ai.seen = [{name:'cursor',label:'Cursor'}];
  await s.poll();
  assert.equal(s.el('signal').textContent, 'Cursor reached Uoink');
  assert.equal(s.el('finish').hidden, false);
  assert.ok(s.calls.some(([path,body]) => path === '/setup/progress' && body.action === 'finish'));
});

test('step labels separate the step number from the spoken name', async () => {
  const s = await screen();
  const labels = s.el('rail').children.map(li=>li.attributes['aria-label']);
  assert.deepEqual(labels, ['Step 1, Save a video, complete','Step 2, Add the button, complete','Step 3, Connect your AI, current']);
});

