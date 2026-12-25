import assert from 'node:assert/strict';
import {test} from 'node:test';
import {setup} from './splash_fixture.mjs';

test('real receipts advance the steps, restore focus once and unlock a first question', async()=>{
  const s=await setup({clients:[{name:'cursor',label:'Cursor',installed:true}]});
  assert.equal(s.page(),'save');
  assert.equal(s.calls.some(([path])=>path==='/diagnose'||path==='/settings'),false);
  assert.equal(s.calls.find(([path])=>path==='/token')[2]['X-Uoink-Client'],'uoink-extension');
  assert.ok(s.calls.filter(([path])=>path.startsWith('/setup/')).every(row=>row[2]['X-Uoink-Token']==='fixture'));
  await s.poll(); assert.equal(s.page(),'save');
  s.data.saves={count:1,latest:{id:'video',title:'A <short> film',source_kind:'video'}};
  await s.poll(); await s.poll();
  // The result stays on screen until the person moves on.
  assert.equal(s.page(),'save'); assert.equal(s.el('saveTitle').textContent,"It's in your library");
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “A <short> film”');
  assert.equal(s.el('skip').hidden,true);
  await s.act('after-save'); assert.equal(s.page(),'button');
  assert.equal(s.el('firstReceipt').textContent,'✓ Saved “A <short> film”');
  s.data.extension.seen=true; await s.poll(); await s.poll();
  assert.equal(s.page(),'ai'); assert.match(s.el('step2')['aria-label'],/Add the button, complete/);
  assert.deepEqual(s.calls.filter(c=>c[0]==='focus'),[['focus']]);
  assert.deepEqual(s.calls.filter(c=>c[0]==='/setup/progress').map(c=>c[1].action),['extension']);
  s.data.ai.detected.agents[0].connected=true; await s.poll();
  assert.equal(s.el('restart').textContent,'Waiting for Cursor to reach Uoink. If it stays here, open the app.');
  assert.equal(s.el('finish').hidden,true);
  assert.equal(s.el('prompt').hidden,true);
  s.data.ai.seen=[{name:'cursor',label:'Cursor',last_seen_at:123}];
  await s.poll(); assert.equal(s.el('signal').textContent,'Cursor reached Uoink');
  await s.act('question'); assert.match(s.clipboard.at(-1),/A <short> film/);
  assert.equal(s.el('finish').hidden,false); await s.act('finish'); assert.equal(s.page(),'done');
  assert.equal(s.calls.filter(c=>c[0]==='/setup/progress').at(-1)[1].action,'finish');
});
test('skip is temporary and never earns a check or a completion receipt', async()=>{
  const s=await setup(); await s.act('skip'); assert.equal(s.page(),'button');
  assert.match(s.el('step1')['aria-label'],/skipped/); assert.equal(s.el('firstReceipt').hidden,true);
  await s.act('skip'); assert.equal(s.page(),'ai'); assert.equal(s.el('saveReceipt').hidden,true);
  assert.match(s.el('aiIntro').textContent,/find a supported desktop app/);
  await s.act('skip'); assert.equal(s.page(),'done'); assert.match(s.el('signal').textContent,/paused/);
  assert.match(s.el('doneCopy').textContent,/Nothing is saved yet/);
  assert.equal(s.calls.some(c=>c[0]==='/setup/progress'),false);
  const next=await setup(); assert.equal(next.page(),'save');
});
const VIDEO={ok:true,source:'youtube_video',endpoint:'/extract',payload_key:'url',canonical:'https://www.youtube.com/watch?v=jNQXAC9IVRw'};
const gate=()=>{let open;const wait=new Promise(resolve=>{open=resolve;});return {wait,open};};

test('a pasted link saves without the browser button and opens the saved video', async()=>{
  const hold=gate(), opened=[]; let ref='', phase='downloading video', s;
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{
    '/detect':VIDEO,
    '/extract':async body=>{ref=body.capture_ref;await hold.wait;
      s.data.saves={count:1,latest:{id:'jNQXAC9IVRw',title:'Me at the zoo',source_kind:'video'}};return {ok:true};},
    '/jobs':()=>({ok:true,live_captures:[{capture_ref:'another',phase:'metadata'},...(ref?[{capture_ref:ref,phase}]:[])]})}});
  s.el('firstLink').value='  https://youtu.be/jNQXAC9IVRw ';
  await s.key('firstLink','Enter');
  assert.equal(s.el('saveTitle').textContent,'Saving your video');
  assert.equal(s.el('saveForm').hidden,true); assert.equal(s.el('saving').hidden,false);
  assert.equal(s.calls.find(c=>c[0].startsWith('/detect'))[0],'/detect?url='+encodeURIComponent('https://youtu.be/jNQXAC9IVRw'));
  assert.deepEqual(s.calls.find(c=>c[0]==='/extract')[1],{url:VIDEO.canonical,capture_ref:ref});
  await s.poll(); assert.equal(s.el('savePhase').textContent,'Downloading the video');
  phase='transcribing'; await s.poll(); assert.equal(s.el('savePhase').textContent,'Getting the transcript');
  assert.equal(s.el('skip').textContent,'Continue while it saves');
  hold.open(); for(let i=0;i<6;i++) await new Promise(resolve=>setImmediate(resolve));
  assert.equal(s.page(),'save'); assert.equal(s.el('saveTitle').textContent,"It's in your library");
  await s.act('open-saved'); assert.deepEqual(opened,['jNQXAC9IVRw']);
  assert.equal(s.page(),'save');
});

test('links that cannot be a first save say what to do and keep what was typed', async()=>{
  const cases=[
    ['', null, 'Paste a video link first.'],
    ['cat videos',{ok:false,note:'unused'},"That doesn't look like a link. In YouTube, copy the address of the video's page and paste it here."],
    ['https://www.youtube.com/@channel',{ok:false,note:"That's a YouTube page, not a video."},"That's a YouTube page, not a video."],
    ['https://www.youtube.com/playlist?list=PL1',{ok:true,source:'youtube_playlist',endpoint:'/playlists',payload_key:'url'},/more than one item/],
    ['https://example.com/feed.xml',{ok:true,source:'podcast_feed',endpoint:'/podcasts/feeds',payload_key:'feed_url'},/more than one item/],
    ['https://example.com/a',{ok:true,source:'web_page',endpoint:'/extract/page',payload_key:'url',needs_allow:true},/needs your OK/]];
  for (const [link,answer,message] of cases) {
    const s=await setup({routes:{'/detect':answer||{ok:false}}});
    s.el('firstLink').value=link; await s.act('save-link');
    if (message instanceof RegExp) assert.match(s.el('saveError').textContent,message);
    else assert.equal(s.el('saveError').textContent,message);
    assert.equal(s.el('saveError').hidden,false); assert.equal(s.el('firstLink').value,link);
    assert.equal(s.el('saveForm').hidden,false);
    assert.deepEqual(s.calls.filter(c=>!/^\/(token|setup|jobs|detect)/.test(c[0])),[],'nothing is captured');
  }
});

test('a failed first save says why, points at nothing it does not show and allows a retry', async()=>{
  let tries=0;
  const s=await setup({routes:{'/detect':VIDEO,'/extract':()=>++tries===1
    ?{ok:false,error:"The source came down, but the local media step tripped. Details are tucked below."}
    :{ok:false,error:"Uoink couldn't reach YouTube. Check your internet connection, then try again."}}});
  await s.act('example');
  assert.equal(s.el('firstLink').value,VIDEO.canonical);
  assert.equal(s.el('saveError').textContent,'The source came down, but the local media step tripped.');
  await s.act('save-link'); assert.equal(tries,2);
  assert.match(s.el('saveError').textContent,/internet connection/);
  assert.equal(s.el('saveForm').hidden,false);
});

test('a queued first save says what it waits for, offers another link and still shows the result', async()=>{
  const s=await setup({routes:{'/detect':VIDEO,'/jobs':{ok:true,live_captures:[{capture_ref:null,phase:'download'}]},
    '/extract':{ok:true,queued:true,reason:'capture_busy',message:'unused'}}});
  await s.act('example');
  assert.equal(s.el('savePhase').textContent,'Waiting for another save to finish');
  await s.poll(); assert.equal(s.el('savePhase').textContent,'Waiting for another save to finish');
  assert.equal(s.el('tryAnother').hidden,false);
  s.data.saves={count:1,latest:{id:'x',title:'',source_kind:'video'}}; await s.poll();
  assert.equal(s.el('savedTitle').textContent,'✓ First save in your library');
});

test('a save already running when setup opens is shown, and the paste box comes back if it ends', async()=>{
  let live=[{capture_ref:null,phase:'waiting'}];
  const s=await setup({routes:{'/jobs':()=>({ok:true,live_captures:live})}});
  assert.equal(s.el('saveTitle').textContent,'Saving your video');
  live=[]; await s.poll();
  assert.equal(s.el('saveTitle').textContent,'Save your first video'); assert.equal(s.el('saveForm').hidden,false);
});

test('explicit opt-out persists and closes', async()=>{
  const s=await setup(); await s.act('hide');
  assert.deepEqual(s.calls.filter(c=>c[0]==='/setup/progress').map(c=>c[1].action),['hide']);
  assert.ok(s.calls.some(c=>c[0]==='close'));
});
test('existing library advances without refocusing and a configured app needs an initialize', async()=>{
  const s=await setup({extension:true,count:1001,clients:[{name:'claude-code',label:'Claude Code',installed:true,connected:true}]});
  assert.equal(s.page(),'ai');assert.equal(s.calls.some(c=>c[0]==='focus'),false);
  assert.match(s.el('saveReceipt').textContent,/1,001/); assert.equal(s.el('finish').hidden,true);
  await s.act('command');assert.match(s.clipboard.at(-1),/^claude mcp add/);
});
test('Safari gets supported-browser copy and the Store opens in the selected Chromium app', async()=>{
  const s=await setup({browser:{id:'brave',name:'Brave',installed:true,is_default:false,url:'brave://extensions/'},store:'https://example.test/store'});
  await s.act('youtube');assert.ok(s.calls.some(c=>c[0]==='/open-last-youtube?browser=brave'));
  await s.act('skip');
  assert.match(s.el('browserCopy').textContent,/Chrome, Edge, Brave, Arc or Comet/);
  assert.equal(s.el('browserAction').textContent,'Open store in Brave');await s.act('browser');
  assert.deepEqual(s.calls.find(c=>c[0]==='/setup/browser')[1],{action:'store',browser:'brave'});
  await s.act('advanced');assert.equal(s.el('unpacked').hidden,false);
});
test('manual setup and Desktop installer wait for an actual MCP receipt', async()=>{
  let s=await setup({extension:true,count:1});assert.equal(s.el('prompt').hidden,true);
  s=await setup({extension:true,count:1,clients:[{name:'claude-desktop',label:'Claude Desktop',installed:true}]});
  await s.act('bundle');assert.ok(s.calls.some(c=>c[0]==='open'&&c[1].endsWith('.mcpb')));
  assert.equal(s.el('finish').hidden,true);
});

test('a returning user sees the app that reached Uoink first', async()=>{
  const s=await setup({extension:true,count:1,clients:[
    {name:'claude-desktop',label:'Claude Desktop',installed:true},
    {name:'cursor',label:'Cursor',installed:true}],
    seen:[{name:'cursor',label:'Cursor',last_seen_at:123}]});
  assert.equal(s.el('aiTitle').textContent,'Cursor reached Uoink');
  assert.equal(s.el('signal').textContent,'Cursor reached Uoink');
});

test('a returning user can permanently dismiss setup after skipping AI', async()=>{
  const s=await setup({extension:true,count:1});
  assert.equal(s.page(),'ai');
  await s.act('skip');
  assert.equal(s.el('hideSetup').hidden,false);
  assert.equal(s.calls.some(c=>c[0]==='/setup/progress' && c[1].action==='finish'),false);
  await s.act('hide');
  assert.ok(s.calls.some(c=>c[0]==='/setup/progress' && c[1].action==='hide'));
});

test('an upgraded helper sees an installed button even with a cached token', async()=>{
  const {makeEnv, jsonResponse, settle}=await import('./ext_fake_env.mjs');
  let pid=41, attempts=0;
  const worker=makeEnv({fetch:async(url,init={})=>{
    if(String(url).endsWith('/health')) return jsonResponse({ok:true,pid,version:'fixture'});
    if(String(url).endsWith('/token')){
      assert.equal(init.method,'POST');
      attempts++;
      return jsonResponse({ok:true,token:'fixture'});
    }
    return jsonResponse({ok:true});
  }});
  worker.store.local.yoink_token='cached';
  worker.load('background.js');
  await settle();
  assert.equal(attempts,1);
  await worker.ctx.checkHealthAndUpdateBadge(); await settle();
  assert.equal(attempts,1);
  pid++;
  await worker.ctx.checkHealthAndUpdateBadge(); await settle();
  assert.equal(attempts,2);
});
