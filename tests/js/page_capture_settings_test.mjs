// Real settings functions, fake DOM and transport. No helper, files, or network writes.
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
const page = readFileSync(new URL('../../assets/dashboard/index.html', import.meta.url), 'utf8');
const logic = page.slice(page.indexOf('    const SETTINGS_FIELDS'), page.indexOf('    async function postHelper'));
const authLogic = page.slice(page.indexOf('    async function authFetch('), page.indexOf('    function prettyHook('));
const refreshLogic = page.slice(page.indexOf('    let podcastStorageVersion'), page.indexOf('    function diagnoseSummary('));
const folderLogic = page.slice(page.indexOf('    async function pickOutputFolder()'), page.indexOf('    async function retryWithLiteMode('));
const discoveryLogic = page.slice(page.indexOf('    const discoveryState ='), page.indexOf('    function renderSources()'));
const tick = async () => { for (let i = 0; i < 8; i++) await new Promise(r => setImmediate(r)); };
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b; }); return {promise,resolve,reject}; };

function setup() {
  const nodes = new Map(), writes = [], storage = new Map();
  class El {
    constructor(id, attrs='') {
      this.id=id; this.value=''; this.checked=false; this.type=/type="([^"]*)"/.exec(attrs)?.[1] || 'text';
      this.min=/min="([^"]*)"/.exec(attrs)?.[1]; this.max=/max="([^"]*)"/.exec(attrs)?.[1];
      this.dataset={}; this.attrs={}; this.events={}; this.textContent=''; this.innerHTML=''; this.children=[];
      const classes=new Set(); this.classList={toggle:(n,on)=>on?classes.add(n):classes.delete(n), contains:n=>classes.has(n)};
    }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    setAttribute(k,v) { this.attrs[k]=v; }
    getAttribute(k) { return this.attrs[k] || null; }
    emit(name) { for(const f of this.events[name] || []) f({target:this}); }
    appendChild(el) { this.children.push(el); return el; }
    replaceChildren(...els) { this.children=[...els]; this.textContent=''; }
  }
  for(const m of page.slice(0,page.indexOf('<script>')).matchAll(/<\w+\b([^>]*\bid="([^"]+)"[^>]*)>/g)) nodes.set(m[2],new El(m[2],m[1]));
  for(const m of page.matchAll(/data-setting-retry="([^"]+)"/g)) nodes.get(`${m[1]}SaveRetry`).dataset.settingRetry=m[1];
  const document={ getElementById:id=>nodes.get(id) || null, createElement:tag=>Object.assign(new El(''),{tagName:tag.toUpperCase()}), querySelectorAll:sel=>sel==='[data-setting-retry]'?[...nodes.values()].filter(n=>n.dataset.settingRetry):[] };
  const state={settings:{},token:'fake-token'};
  let handler = async (path,opts) => {
    const body=opts.body?JSON.parse(opts.body):{};
    if(path==='/settings') return {ok:true,settings:{...body}};
    return {ok:true};
  };
  const c=vm.createContext({document,state,els:Object.fromEntries(nodes),console,AbortController,
    window:{setTimeout,clearTimeout,location:{origin:'http://fixture.invalid'}},
    localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
    confirm:()=>true,
    authFetch:async (path,opts={})=>{writes.push({path,body:opts.body?JSON.parse(opts.body):null});return handler(path,opts);},
    renderRolePicker:role=>{nodes.get('rolePicker').value=role;},
    renderTopics:topics=>{nodes.get('topicList').value=JSON.stringify(topics);},
    syncWhisperModelOptions:()=>{},reliabilityStatusText:()=>'',renderReliabilityStatus:()=>{},renderWritingScreenshots:()=>{},renderAgentSetup:()=>{},renderAutoUoinkStatus:()=>{},renderLibraryMirrorFromSettings:()=>{},
    readTopicEditor:()=>[{name:'Research',keywords:['source']}],
    outputFolderPathFromSettings:()=>state.settings.output_dir_configured,
    renderOutputFolder:path=>{nodes.get('outputFolder').value=path;},
    htmlEscape:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    prettyHook:type=>String(type).replaceAll('_',' '),
  });
  vm.runInContext(discoveryLogic + logic + refreshLogic + folderLogic,c);
  c.wireSettingsAutosave();
  return {c,nodes,writes,storage,state,setHandler:fn=>{handler=fn;},run:code=>vm.runInContext(code,c),
    useHttp:(status,body)=>{
      c.getToken=async()=>state.token;
      c.fetch=async(path,opts={})=>{
        writes.push({path,body:opts.body?JSON.parse(opts.body):null});
        return {ok:status>=200&&status<300,status,text:async()=>JSON.stringify(body)};
      };
      vm.runInContext(authLogic,c);
    },
    status:id=>nodes.get(`${id}SaveStatus`).textContent,
    change:(id,value)=>{const el=nodes.get(id);if(el.type==='checkbox')el.checked=value;else el.value=String(value);el.emit('input');el.emit('change');},
    flush:async()=>{await tick();await vm.runInContext('settingsWriteQueue',c);await tick();}};
}

const pagePolicyCases = {
  async defaults_and_labels() {
    const p = setup();
    assert.ok(p.nodes.has('pageCaptureSites'), 'human page policy needs a visible control');
    assert.ok(p.nodes.has('agentPageCapture'), 'agent opt-in needs a visible control');
    p.c.hydrateSettings({settings:{}}, {});
    assert.equal(p.nodes.get('pageCaptureSites').value, 'public');
    assert.equal(p.nodes.get('agentPageCapture').value, 'listed');
    assert.deepEqual(p.writes, [], 'loading settings never grants access');
    for (const id of ['pageCaptureSites', 'agentPageCapture']) {
      assert.match(page, new RegExp('for="' + id + '"'), 'control has a label');
      assert.ok(p.nodes.has(id + 'SaveStatus'), 'control has save feedback');
    }
    const block = page.slice(page.indexOf('<h2>Sites Uoink works on</h2>'), page.indexOf('<h2>Clipboard screenshots</h2>'));
    assert.ok(!block.includes('agent_page_capture'), 'instructions use visible labels');
    assert.ok(!page.includes('Add a domain when page capture is ready.'), 'site-list help describes the shipped feature');
  },
  async choices_save_one_field() {
    const p = setup();
    assert.ok(p.nodes.has('agentPageCapture'), 'agent opt-in needs a visible control');
    p.change('agentPageCapture', 'public');
    await p.flush();
    assert.deepEqual(p.writes, [{path:'/settings',body:{agent_page_capture:'public'}}]);
    assert.equal(p.state.settings.agent_page_capture, 'public');
    assert.equal(p.status('agentPageCapture'), 'Saved');
    p.change('pageCaptureSites', 'listed');
    await p.flush();
    assert.deepEqual(p.writes[1], {path:'/settings',body:{page_capture_sites:'listed'}});
    assert.equal(p.state.settings.page_capture_sites, 'listed');
  },
  async refusal_does_not_confirm_access() {
    const p = setup();
    assert.ok(p.nodes.has('agentPageCapture'), 'agent opt-in needs a visible control');
    p.state.settings = {agent_page_capture:'listed'};
    p.useHttp(403, {ok:false,code:'consent_required',error:'Only the owner can change the page capture rules.'});
    p.change('agentPageCapture', 'public');
    await p.flush();
    assert.equal(p.state.settings.agent_page_capture, 'listed');
    assert.match(p.status('agentPageCapture'), /^Not saved:/);
    assert.equal(p.nodes.get('agentPageCapture').attrs['aria-invalid'], 'true');
  },
};
let failed = 0;
for (const [name, run] of Object.entries(pagePolicyCases)) {
  try { await run(); console.log('PASS', name); }
  catch (error) { failed++; console.error('FAIL', name, error.message); }
}
console.log(`${Object.keys(pagePolicyCases).length} page policy cases; ${failed} failed`);
process.exitCode = failed ? 1 : 0;
