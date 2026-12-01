import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';

const html = readFileSync(new URL('../../assets/dashboard/index.html', import.meta.url), 'utf8');
const begin = html.indexOf('    function restartAgentButton(');
const end = html.indexOf('    async function connectAgent(', begin);
assert.ok(begin >= 0 && end > begin);
const code = html.slice(begin, end);

test('an extension-only Claude install has a configured settings heading', () => {
  const markup = html.slice(html.indexOf('    function agentSetupMarkup()'), html.indexOf('    function renderAgentSetup()'));
  const context = vm.createContext({state:{agentDetectionLoaded:true,agents:[{
    name:'claude-desktop',label:'Claude Desktop',installed:true,connected:false,extension_installed:true}]},
    connectedAgents:()=>[], htmlEscape:v=>v, restartAgentButton:()=>''});
  assert.match(vm.runInContext(markup+'agentSetupMarkup()',context),/<strong>Claude Desktop configured<\/strong>/);
  assert.match(html, /class="reconnect-banner hidden" id="agentReconnectNotice"/);
});

test('dashboard update notice offers a restart, waits for the click, then clears on evidence', async () => {
  const calls = [], timers = [], messages = [];
  const notice = {};
  const agent = {name:'claude-desktop', label:'Claude Desktop', running:true, can_restart:true};
  let missing = true;
  let actionState = 'opened';
  const context = vm.createContext({
    htmlEscape: value => value, document:{getElementById: () => notice},
    authFetch: async (path, options) => {
      calls.push([path, options]);
      return path === '/agents/reconnect' ? {agents: missing ? [agent] : []} : {state:actionState};
    },
    setHidden:(el, hidden) => { el.hidden = hidden; },
    window:{setTimeout: fn => timers.push(fn), clearTimeout(){}}, showToast: message => messages.push(message),
    loadAgentSetup: async () => {}
  });
  vm.runInContext(code, context);
  await context.loadReconnectNotice();
  assert.equal(notice.hidden,false);
  assert.match(notice.innerHTML,/Restart Claude Desktop to reconnect Uoink/);
  assert.match(notice.innerHTML,/Restart Claude Desktop for me/);
  assert.match(notice.innerHTML,/Your chats are kept/);
  assert.deepEqual(calls.map(c => c[0]), ['/agents/reconnect']);
  const button = {dataset:{restartAgent:agent.name,action:'restart'}};
  await context.restartAgent(button);
  assert.equal(calls[1][0], '/agents/restart/claude-desktop');
  assert.deepEqual(JSON.parse(calls[1][1].body), {action:'restart'});
  assert.match(messages.at(-1),/Waiting/);
  actionState = 'failed';
  await context.restartAgent(button);
  assert.match(messages.at(-1), /Quit the app fully, then reopen it/);
  assert.equal(button.disabled,false);
  missing = false;
  await timers.shift()();
  assert.equal(notice.hidden,true);
  assert.equal(timers.length,0);
});

test('a closed desktop notice offers Open and dismisses this release', async () => {
  const notice = {}, posts = [];
  const agent = {name:'cursor',label:'Cursor',running:false,can_restart:true,release:'3.20.0'};
  const context = vm.createContext({
    htmlEscape: v=>v, document:{getElementById:()=>notice}, window:{setTimeout(){},clearTimeout(){}},
    setHidden:(el,v)=>{el.hidden=v;}, authFetch:async(path, options)=>{
      if (options) posts.push([path,JSON.parse(options.body)]);
      return {agents:posts.length ? [] : [agent]};
    }
  });
  vm.runInContext(code, context);
  await context.loadReconnectNotice();
  assert.match(notice.innerHTML,/Open Cursor to reconnect Uoink/);
  assert.match(notice.innerHTML,/Dismiss/);
  await context.dismissReconnect({dataset:{dismissReconnect:'cursor',release:'3.20.0'}});
  assert.deepEqual(posts,[['/agents/reconnect/dismiss',{name:'cursor',release:'3.20.0'}]]);
  assert.equal(notice.hidden,true);
});

