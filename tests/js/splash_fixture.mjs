// Run the shipped inline script, including bootstrap and scheduled polls.
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../../assets/splash/index.html', import.meta.url), 'utf8');
const open = html.indexOf('<script>'), close = html.lastIndexOf('</script>');
if (open < 0 || close < open) throw new Error('assets/splash/index.html has no complete inline script');
const script = html.slice(open + '<script>'.length, close);
export const tick = () => new Promise(resolve => setImmediate(resolve));

export async function setup({browser, store = '', clients = [], seen = [], count = 0, extension = false,
  routes = {}, api = {}} = {}) {
  const elements = new Map(), calls = [], timers = new Map(), clipboard = [];
  let serial = 0;
  function element(id) {
    if (elements.has(id)) return elements.get(id);
    const classes = new Set(), listeners = new Map();
    const el = {
      id, listeners, textContent:'', hidden:false, dataset:{}, children:[], style:{}, value:'',
      setAttribute(k,v){this[k]=v;}, removeAttribute(k){delete this[k];}, focus(){},
      addEventListener(k,v){listeners.set(k,v);}, removeEventListener(k){listeners.delete(k);},
      classList:{add:k=>classes.add(k), remove:k=>classes.delete(k), toggle:(k,v)=>v?classes.add(k):classes.delete(k)},
      querySelector:k=>element(id+k),
      replaceChildren(...kids){this.children=kids;this.value=kids[0]?.value || '';},
    };
    elements.set(id,el);
    return el;
  }
  element('rail').children = [1,2,3].map(n=>element('step'+n));
  element('saveSteps').children = [1,2,3,4,5].map(n=>element('bar'+n));
  const data = {extension:{seen:extension,last_seen_at:extension?100:null},
    saves:{count,latest:count?{id:'clip',title:'Field notes',source_kind:'video'}:null},
    ai:{seen,detected:{ok:true,agents:clients,any_installed:clients.length>0}}};
  // The library, for /setup/status?item=<id>. The latest save is always in it.
  const items = {}, find = id => items[id] ?? (data.saves.latest?.id===id ? data.saves.latest : null);
  const options = {extension:{browser:browser || {id:'chrome',name:'Chrome',is_default:true,installed:true,url:'chrome://extensions/'},
      path:'fixture/extension',manifest_exists:true,store_url:store,sentinel_exists:false},
    claude_command:'claude mcp add uoink -- fixture',mcpb_url:'https://example.test/desktop.mcpb'};
  const win = element('window');
  win.setTimeout = (fn,ms)=>{timers.set(++serial,{fn,ms});return serial;};
  win.clearTimeout = id=>timers.delete(id);
  win.pywebview={api:{focus_after_extension:()=>calls.push(['focus']),close:()=>calls.push(['close']),
    open_url:url=>calls.push(['open',url]), ...api}};
  const context = vm.createContext({window:win,document:{...element('doc'),getElementById:element,querySelector:element},
    navigator:{clipboard:{writeText:v=>clipboard.push(v)}},location:{search:'',origin:'http://127.0.0.1:5179'},URLSearchParams,URL,
    Option:class {constructor(text,value){this.text=text;this.value=value;}},
    fetch:async(path,init={})=>{
      const body=init.body && JSON.parse(init.body);
      calls.push([path,body,init.headers]);
      const route = routes[path.split('?')[0]];
      if (route) {
        const reply = typeof route==='function' ? await route(body, path) : route;
        return {ok:reply.ok!==false || path.startsWith('/detect'),status:reply.ok===false?502:200,json:async()=>structuredClone(reply)};
      }
      const value = path==='/token'?{ok:true,token:'fixture'}:path==='/setup/options'?options:
        path==='/setup/status'?data:path.startsWith('/setup/status?item=')?{...data,item:find(decodeURIComponent(path.split('=')[1]))}:path==='/settings/mcp-config'?{mcp_config:{raw:'{"mcpServers":{}}'}}:{ok:true};
      return {ok:true,status:200,json:async()=>structuredClone(value)};
    }});
  vm.runInContext(script,context);
  await tick();
  return {data,items,calls,clipboard,options,el:element,key:async(id,key)=>{element(id).listeners.get('keydown')({key,preventDefault(){}});await tick();await tick();},page:()=>vm.runInContext('page',context),
    act:async action=>{await vm.runInContext('runAction('+JSON.stringify(action)+')',context);await tick();},
    poll:async()=>{const entry=[...timers].find(([,t])=>t.ms===2000);if (!entry) throw Error('Missing scheduled status poll');
      timers.delete(entry[0]);await entry[1].fn();await tick();}};
}
