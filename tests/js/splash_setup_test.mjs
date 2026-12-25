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
const settled=async()=>{for(let i=0;i<8;i++) await new Promise(resolve=>setImmediate(resolve));};
const BLANK={extension:{seen:false},saves:{count:0,latest:null},ai:{seen:[],detected:{agents:[]}}};

test('a pasted link saves without the browser button and opens the saved video', async()=>{
  const hold=gate(), opened=[]; let ref='', phase='downloading video', s;
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{
    '/detect':VIDEO,
    '/extract':async body=>{ref=body.capture_ref;await hold.wait;
      s.data.saves={count:1,latest:{id:'jNQXAC9IVRw',title:'Me at the zoo',source_kind:'video'}};return {ok:true,item_id:'jNQXAC9IVRw',title:'Me at the zoo'};},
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
    ...['https://x.com/nasa/status/1870000000000000000','x.com/nasa','https://www.twitter.com/a/status/2','https://mobile.twitter.com/a/status/2','https://x.com/a/article/3','https://t.co/abc',
      'https://x.com?lang=en','twitter.com#home','https://x.com:443/a/status/12345','x.com:443/a','HTTPS://X.COM/a']
      .map(link=>[link,{ok:true,source:'web_page',endpoint:'/extract/page',payload_key:'url'},"X links don't work in this box. Paste a YouTube link, or choose Save a 19-second video below."]),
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

test('only X itself is turned away as X', async()=>{
  for (const link of ['https://x.co/story','https://twitter.co/story','t.com/story','https://netflix.com/a','https://x.com.example.org/a','https://example.org/x.com/a']) {
    const s=await setup({routes:{'/detect':{ok:true,source:'web_page',endpoint:'/extract/page',payload_key:'url',canonical:link}}});
    s.el('firstLink').value=link; await s.act('save-link');
    assert.ok(s.calls.some(c=>c[0]==='/extract/page'),link);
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

const ZOO={id:'jNQXAC9IVRw',title:'Me at the zoo',source_kind:'video',transcript:true}, OTHER={id:'other',title:'Another save',source_kind:'video',transcript:true};
const UNKNOWN="Uoink can't tell how that save ended. Look in the dashboard before you save it again.";

test('another save finishing never stands in for the one that was asked for', async()=>{
  const hold=gate(), opened=[]; let s, ref='';
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,
    '/extract':async body=>{ref=body.capture_ref;await hold.wait;return {ok:false,error:'This video is private or unavailable in your region.'};},
    '/jobs':()=>({ok:true,live_captures:[{capture_ref:'other',phase:'transcribing'}]})}});
  s.el('firstLink').value=VIDEO.canonical; await s.key('firstLink','Enter');
  await s.poll(); assert.equal(s.el('savePhase').textContent,"Getting the video's details",'not the other save\'s phase');
  s.data.saves={count:1,latest:OTHER}; await s.poll();
  assert.equal(s.el('saveTitle').textContent,'Saving your video'); assert.equal(s.page(),'save');
  hold.open(); for(let i=0;i<6;i++) await new Promise(resolve=>setImmediate(resolve));
  assert.equal(s.page(),'save'); assert.equal(s.el('saveForm').hidden,false);
  assert.equal(s.el('saveError').textContent,'This video is private or unavailable in your region.');
  await s.poll(); assert.equal(s.el('saveError').hidden,false,'the reason stays');
  assert.deepEqual(opened,[]); assert.equal(s.el('skip').hidden,false);
});

test('Open it opens the save it names, whatever lands afterwards', async()=>{
  const opened=[]; let s;
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,
    '/extract':()=>{s.data.saves={count:1,latest:ZOO};return {ok:true,item_id:ZOO.id,title:ZOO.title};}}});
  await s.act('example'); s.data.saves={count:2,latest:OTHER}; await s.poll();
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
  await s.act('open-saved'); assert.deepEqual(opened,[ZOO.id]);
  s.data.saves={count:0,latest:null}; await s.poll();
  assert.equal(s.el('saveForm').hidden,false,'an emptied library goes back to the box');
});

// Reply shapes below are the helper's own; tests/test_first_capture.py checks them there.
const row=(status,more={})=>({ok:true,row:{pending_id:23,status,error:null,item:null,...more}});
const LIVE={ok:true,queued:true,pending_id:23,retry_after:'2026-12-25T10:00:00',reason:'live_stream',
  live_state:'is_live',behavior:'wait_for_end',title:'Launch day, live'};

test('a queued save follows its own row to how it ended', async()=>{
  const run=async(...ends)=>{
    let reply=row('pending'); const opened=[], asked=[];
    const s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,'/extract':LIVE,
      '/queue/status':(_,path)=>{asked.push(path);return reply;}}});
    await s.act('example'); await s.poll();
    assert.equal(s.el('savePhase').textContent,'Waiting for the live stream to end');
    if (ends.at(-1).row?.item) s.items[ZOO.id]=ZOO;
    for (reply of ends) await s.poll();
    assert.ok(asked.every(path=>path==='/queue/status?pending_id=23'),'asks about its own row only');
    await s.act('open-saved');
    return {s,opened};
  };
  let {s}=await run(row('running')); assert.equal(s.el('savePhase').textContent,'Saving it now');
  ({s}=await run(row('running'),row('pending'))); assert.equal(s.el('savePhase').textContent,'Waiting for the live stream to end');
  ({s}=await run(row('failed',{error:'code\nYouTube kept refusing this one.'})));
  assert.equal(s.el('saveError').textContent,'YouTube kept refusing this one.'); assert.equal(s.el('saveForm').hidden,false);
  ({s}=await run(row('cancelled'))); assert.match(s.el('saveError').textContent,/stopped before it finished/);
  // A helper that is busy or restarting is not an answer.
  ({s}=await run({ok:false,error:'too many requests'})); assert.equal(s.el('saveError').hidden,true);
  assert.equal(s.el('saving').hidden,false);
  const won=await run(row('publishing'),row('succeeded',{item:{id:ZOO.id,title:ZOO.title}}));
  assert.equal(won.s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”'); assert.deepEqual(won.opened,[ZOO.id]);
});

test('a queue record or item that is gone is never read as a result', async()=>{
  const run=async(reply,{found,helper}={})=>{
    const opened=[];
    const s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,'/extract':LIVE,'/queue/status':reply,...helper}});
    await s.act('example'); if (found) s.items[ZOO.id]=ZOO;
    s.data.saves={count:1,latest:OTHER}; await s.poll();
    return {s,opened};
  };
  // Finished, then its history was cleared: the library still has the video.
  let {s,opened}=await run({ok:true,row:null},{found:true});
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
  await s.act('open-saved'); assert.deepEqual(opened,[ZOO.id]);
  // No record and no item, or finished and removed since: say so, claim nothing.
  for (const reply of [{ok:true,row:null},row('succeeded'),row('succeeded',{item:{id:ZOO.id,title:ZOO.title}})]) {
    ({s}=await run(reply)); assert.equal(s.el('saveError').textContent,UNKNOWN);
    assert.equal(s.el('saveForm').hidden,false); assert.equal(s.el('saved').hidden,true);
    await s.poll(); assert.equal(s.el('saveError').textContent,UNKNOWN,'it stays to be read');
  }
  // It turns up after all.
  s.items[ZOO.id]=ZOO; await s.poll(); assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
  // A helper that cannot look yet is asked again.
  let away=false;
  ({s}=await run({ok:true,row:null},{helper:{'/setup/status':(_,path)=>{
    if (path.includes('item=')&&(away=!away)) throw new TypeError('Failed to fetch');
    return {...BLANK,...(path.includes('item=')?{item:ZOO}:{})};}}}));
  assert.equal(s.el('saving').hidden,false); assert.equal(s.el('saveError').hidden,true);
  await s.poll(); assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
});

test('the saved screen promises a transcript only when there is one', async()=>{
  const copy=async item=>{const s=await setup({routes:{'/detect':VIDEO,'/extract':()=>({ok:true,item_id:item.id,title:item.title})}});
    s.items[item.id]=item; await s.act('example'); return s;};
  let s=await copy(ZOO); assert.equal(s.el('savedCopy').textContent,'Open it to read the transcript and search every word.');
  s=await copy({...ZOO,transcript:false}); assert.equal(s.el('savedCopy').textContent,"This one saved without a transcript. Open it to see what's there.");
  // Words that land a moment later correct the screen.
  s.items[ZOO.id]=ZOO; await s.poll(); assert.match(s.el('savedCopy').textContent,/read the transcript/);
  s=await copy({id:'page1',title:'A page',source_kind:'page',transcript:false});
  assert.equal(s.el('savedCopy').textContent,'Open it to read what was saved.');
});

test('a slow older status answer cannot replace the save on screen', async()=>{
  const hold=gate(), opened=[]; let s, slow=false;
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,
    '/setup/status':async()=>{const now=structuredClone({...s?.data||BLANK});if(slow){slow=false;await hold.wait;}return now;},
    '/extract':()=>{s.data.saves={count:2,latest:ZOO};return {ok:true,video_id:ZOO.id,title:ZOO.title};}}});
  s.data.saves={count:1,latest:OTHER};
  s.el('firstLink').value=VIDEO.canonical; slow=true; const polling=s.poll();
  await s.act('save-link'); await settled();
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
  hold.open(); await polling; await settled();
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”');
  assert.match(s.el('firstReceipt').textContent,/2 saves/,'the count did not go back');
  await s.act('open-saved'); assert.deepEqual(opened,[ZOO.id]);
});

test('a save finishing elsewhere leaves a link being typed alone', async()=>{
  const s=await setup({routes:{'/detect':VIDEO,'/extract':LIVE,'/queue/status':row('pending'),
    '/jobs':{ok:true,live_captures:[{capture_ref:null,phase:'download'}]}}});
  await s.act('example'); await s.act('another');
  s.el('firstLink').value='https://youtu.be/dQw4'; s.el('firstLink').listeners.get('input')();
  await s.poll(); assert.equal(s.el('saveForm').hidden,false,'not swapped for a progress view');
  s.data.saves={count:1,latest:OTHER};
  for (let i=0;i<2;i++) { await s.poll(); assert.equal(s.page(),'save'); assert.equal(s.el('saveForm').hidden,false); }
  assert.equal(s.el('firstLink').value,'https://youtu.be/dQw4');
});

test('a failed save keeps its reason while another save runs', async()=>{
  let live=[];
  const s=await setup({routes:{'/detect':VIDEO,'/extract':{ok:false,error:'This video is private.'},'/jobs':()=>({ok:true,live_captures:live})}});
  await s.act('example'); live=[{capture_ref:null,phase:'download'}];
  s.el('firstLink').value=''; await s.poll();
  assert.equal(s.el('saveForm').hidden,false); assert.equal(s.el('saveError').textContent,'This video is private.');
});

test('a helper that goes away mid-save is named, and the save still shows if it landed', async()=>{
  const opened=[];
  const lost=async(more={})=>{const s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':VIDEO,
    '/extract':()=>{throw new TypeError('Failed to fetch');},
    // A long video's details file can be refused. It must not be asked for.
    ['/yoinks/'+ZOO.id+'/details']:{ok:false,error:'sidecar file too large'},...more}});
    await s.act('example'); return s;};
  let s=await lost();
  assert.match(s.el('saveError').textContent,/^Uoink stopped answering for a moment\. If the video/);
  s.data.saves={count:1,latest:OTHER}; await s.poll(); assert.equal(s.el('saveForm').hidden,false,'not ours');
  // Ours landed, and another save landed on top of it before the next look.
  s.items[ZOO.id]=ZOO; s.data.saves={count:3,latest:OTHER}; await s.poll();
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Me at the zoo”'); assert.equal(s.el('saveError').hidden,true);
  await s.act('open-saved'); assert.deepEqual(opened,[ZOO.id]);
  // A new link in the box means they moved on.
  s=await lost(); s.el('firstLink').value='https://youtu.be/dQw4'; s.el('firstLink').listeners.get('input')();
  s.data.saves={count:1,latest:ZOO}; await s.poll();
  assert.equal(s.el('saveForm').hidden,false); assert.equal(s.el('firstLink').value,'https://youtu.be/dQw4');
  // So does leaving the step. It never pulls them back.
  s=await lost(); await s.act('skip'); s.items[ZOO.id]=ZOO; s.data.saves={count:1,latest:ZOO}; await s.poll();
  assert.equal(s.page(),'button');
  // No id to look for: say where to look.
  s=await lost({'/detect':{ok:true,source:'web_page',endpoint:'/extract',payload_key:'url',canonical:'https://example.com/a'}});
  assert.match(s.el('saveError').textContent,/Look in the dashboard/);
});

test('two saves with one title: Open it opens the one asked for', async()=>{
  const clip={id:'7345678912345678901',title:'Same'}, twin={id:'abcdefghijk',title:'Same'}, opened=[]; let s;
  const TIKTOK={ok:true,source:'short_video',endpoint:'/extract',payload_key:'url',canonical:'https://www.tiktok.com/@a/video/7345678912345678901'};
  s=await setup({api:{open_item:id=>opened.push(id)},routes:{'/detect':TIKTOK,
    '/extract':()=>{s.data.saves={count:2,latest:twin};return {ok:true,item_id:clip.id,title:clip.title};}}});
  s.items[clip.id]=clip; s.el('firstLink').value=TIKTOK.canonical; await s.act('save-link'); await s.act('open-saved');
  assert.deepEqual(opened,[clip.id]);
});

test('an error being read stays while other saves start and land', async()=>{
  let live=[];
  const s=await setup({routes:{'/detect':{ok:false,note:"That's a YouTube page, not a video."},'/jobs':()=>({ok:true,live_captures:live})}});
  await s.act('save-link'); live=[{capture_ref:null,phase:'download'}]; await s.poll();
  assert.equal(s.el('saveError').textContent,'Paste a video link first.'); assert.equal(s.el('saveForm').hidden,false);
  s.el('firstLink').value='https://www.youtube.com/@channel'; await s.act('save-link');
  s.data.saves={count:1,latest:OTHER}; await s.poll(); await s.poll();
  assert.equal(s.page(),'save'); assert.equal(s.el('saveError').textContent,"That's a YouTube page, not a video.");
  assert.equal(s.el('signal').textContent,'Your library has its first save');
});

test('the link keeps its Shorts format and start time', async()=>{
  for (const [link,source,url] of [
    ['https://www.youtube.com/shorts/jNQXAC9IVRw','short_video','https://www.youtube.com/shorts/jNQXAC9IVRw'],
    ['https://youtu.be/jNQXAC9IVRw?si=x&t=13','youtube_video',VIDEO.canonical+'&t=13'],
    ['youtu.be/jNQXAC9IVRw?t=13','youtube_video',VIDEO.canonical+'&t=13'],
    ['www.youtube.com/watch?v=jNQXAC9IVRw&t=1m3s','youtube_video',VIDEO.canonical+'&t=1m3s'],
    [VIDEO.canonical+'&t=<b>','youtube_video',VIDEO.canonical]]) {
    const s=await setup({routes:{'/detect':{...VIDEO,source},'/extract':{ok:true}}});
    s.el('firstLink').value=link; await s.act('save-link');
    assert.equal(s.calls.find(c=>c[0]==='/extract')[1].url,url);
  }
});

test('a queued first save says what it waits for, offers another link and still shows the result', async()=>{
  const s=await setup({routes:{'/detect':VIDEO,'/jobs':{ok:true,live_captures:[{capture_ref:null,phase:'download'}]},
    '/queue/status':{ok:true,row:{pending_id:4,status:'pending',error:null,item:null}},
    '/extract':{ok:true,queued:true,reason:'capture_busy',message:'unused',pending_id:4}}});
  await s.act('example');
  assert.equal(s.el('savePhase').textContent,'Waiting for another save to finish');
  await s.poll(); assert.equal(s.el('savePhase').textContent,'Waiting for another save to finish');
  assert.equal(s.el('tryAnother').hidden,false);
  // The save it waits for is not this one.
  s.data.saves={count:1,latest:OTHER}; await s.poll();
  assert.equal(s.el('savePhase').textContent,'Waiting for another save to finish');
  await s.act('another'); assert.equal(s.page(),'save'); assert.equal(s.el('saveForm').hidden,false);
});

test('a save already running when setup opens is shown, and the paste box comes back if it ends', async()=>{
  let live=[{capture_ref:null,phase:'waiting'}];
  const s=await setup({routes:{'/jobs':()=>({ok:true,live_captures:live})}});
  assert.equal(s.el('saveTitle').textContent,'Saving your video');
  // Nobody is stuck behind it.
  assert.equal(s.el('tryAnother').hidden,false); assert.equal(s.el('hideSetup').hidden,false);
  await s.act('another'); assert.equal(s.el('saveForm').hidden,false);
  await s.poll(); assert.equal(s.el('saveForm').hidden,false);
  s.data.saves={count:1,latest:OTHER}; await s.poll();
  assert.equal(s.el('savedTitle').textContent,'✓ Saved “Another save”');
});
test('the paste box comes back when a save seen running on open ends without a result', async()=>{
  let live=[{capture_ref:null,phase:'waiting'}];
  const s=await setup({routes:{'/jobs':()=>({ok:true,live_captures:live})}});
  live=[]; await s.poll();
  assert.equal(s.el('saveTitle').textContent,'Save your first video'); assert.equal(s.el('saveForm').hidden,false);
});

test('right-click is limited to text in the Windows windows only', async()=>{
  for (const [shell,blocked] of [[{chrome:{webview:{}}},true],[{webkit:{messageHandlers:{}}},false],[{},false]]) {
    const s=await setup(); Object.assign(s.el('window'),shell); let prevented=false;
    s.el('doc').listeners.get('contextmenu')({target:{closest:()=>null},preventDefault(){prevented=true;}});
    assert.equal(prevented,blocked);
  }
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
