import assert from 'node:assert/strict';
import {test} from 'node:test';
import {setup} from './splash_fixture.mjs';

test('real receipts advance the steps, restore focus once and unlock a first question', async()=>{
  const s=await setup({clients:[{name:'cursor',label:'Cursor',installed:true}]});
  assert.equal(s.page(),'button');
  assert.equal(s.calls.some(([path])=>path==='/diagnose'||path==='/settings'),false);
  assert.equal(s.calls.find(([path])=>path==='/token')[2]['X-Uoink-Client'],'uoink-extension');
  assert.ok(s.calls.filter(([path])=>path.startsWith('/setup/')).every(row=>row[2]['X-Uoink-Token']==='fixture'));
  await s.poll(); assert.equal(s.page(),'button');
  s.data.extension.seen=true; await s.poll(); await s.poll();
  assert.equal(s.page(),'save'); assert.equal(s.el('buttonReceipt').hidden,false);
  assert.deepEqual(s.calls.filter(c=>c[0]==='focus'),[['focus']]);
  assert.deepEqual(s.calls.filter(c=>c[0]==='/setup/progress').map(c=>c[1].action),['extension']);
  s.data.saves={count:1,latest:{id:'video',title:'A <short> film',source_kind:'video'}};
  await s.poll(); assert.equal(s.page(),'ai');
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
  const s=await setup(); await s.act('skip'); assert.equal(s.page(),'save');
  assert.equal(s.el('buttonReceipt').hidden,true);
  await s.act('skip'); assert.equal(s.page(),'ai'); assert.equal(s.el('saveReceipt').hidden,true);
  assert.match(s.el('aiIntro').textContent,/find a supported desktop app/);
  await s.act('skip'); assert.equal(s.page(),'done'); assert.match(s.el('signal').textContent,/paused/);
  assert.equal(s.calls.some(c=>c[0]==='/setup/progress'),false);
  const next=await setup(); assert.equal(next.page(),'button');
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
  assert.match(s.el('browserCopy').textContent,/Chrome, Edge, Brave, Arc or Comet/);
  assert.equal(s.el('browserAction').textContent,'Open store in Brave');await s.act('browser');
  assert.deepEqual(s.calls.find(c=>c[0]==='/setup/browser')[1],{action:'store',browser:'brave'});
  await s.act('advanced');assert.equal(s.el('unpacked').hidden,false);
  await s.act('skip');await s.act('youtube');assert.ok(s.calls.some(c=>c[0]==='/open-last-youtube?browser=brave'));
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
