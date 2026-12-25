// Render the first-save and five-app failure states in the Windows webview's client dimensions.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

const require = createRequire(import.meta.url);
let chromium;
try {
  ({chromium} = require(process.env.UOINK_PLAYWRIGHT_PATH || 'playwright'));
} catch (error) {
  if (error.code !== 'MODULE_NOT_FOUND') throw error;
  console.log('SKIP splash layout: Playwright is unavailable.');
  process.exit(77);
}

const browser = await chromium.launch({headless:true, executablePath:process.env.UOINK_HEADLESS_CHROMIUM,
  args:['--disable-gpu','--disable-background-networking']});
const html = readFileSync(new URL('../../assets/splash/index.html', import.meta.url), 'utf8');
const agents = [['claude-desktop','Claude Desktop'], ['codex','ChatGPT'], ['claude-code','Claude Code'],
  ['cursor','Cursor'], ['vscode','VS Code']].map(([name,label])=>({name,label,installed:true}));
try {
  for (const colorScheme of ['light','dark']) {
    const page = await browser.newPage({viewport:{width:640,height:450}, colorScheme});
    await page.route('**/*', route=>{
      const {pathname} = new URL(route.request().url());
      if (pathname === '/splash') return route.fulfill({contentType:'text/html',body:html});
      if (pathname.startsWith('/brand/fonts/')) return route.fulfill({
        path:fileURLToPath(new URL('../../assets'+pathname,import.meta.url))});
      if (pathname === '/agents/connect/codex') return route.fulfill({status:422,json:{
        error:"Uoink couldn't read the settings file ChatGPT and Codex share (config.toml). Nothing was changed. It may have a typo, or a layout Uoink can't edit safely."}});
      const responses = {
        '/token':{token:'fixture'}, '/setup/options':{extension:{sentinel_exists:true},mcpb_url:'https://example.test/bundle'},
        '/setup/status':{extension:{seen:true},saves:{count:1,latest:{title:'Field notes'}},ai:{seen:[],detected:{agents}}}
      };
      return route.fulfill({json:responses[pathname] || {ok:true}});
    });
    await page.goto('http://uoink.test/splash');
    await page.locator('#desktopOptions summary').click();
    await page.locator('#connect-codex').click();
    await page.locator('#feedback').filter({hasText:"couldn't read the settings file"}).waitFor();
    await page.evaluate(()=>document.fonts.ready);
    assert.equal(await page.locator('.app-row:visible').count(), 5);
    assert.equal(await page.locator('#desktopOptions button:visible').count(), 2);
    const fits = await page.locator('.scroll').evaluate(el=>
      el.scrollHeight === el.clientHeight && el.scrollWidth === el.clientWidth);
    assert.ok(fits, 'All five apps, the error, both options and the web fallback must fit at 640×450');
    await page.close();
  }
  // The first screen a new person sees, with its longest answer showing.
  for (const colorScheme of ['light','dark']) {
    const page = await browser.newPage({viewport:{width:640,height:450}, colorScheme});
    let count = 0;
    const title = 'A long talk title that has to wrap onto a second line before it is cut, because people name videos like this one';
    await page.route('**/*', route=>{
      const {pathname} = new URL(route.request().url());
      if (pathname === '/splash') return route.fulfill({contentType:'text/html',body:html});
      if (pathname.startsWith('/brand/fonts/')) return route.fulfill({
        path:fileURLToPath(new URL('../../assets'+pathname,import.meta.url))});
      if (pathname === '/extract') { count = 1; return route.fulfill({json:{ok:true,item_id:'a',title}}); }
      if (pathname === '/detect' && route.request().url().includes('watch')) return route.fulfill({json:{ok:true,
        source:'youtube_video',endpoint:'/extract',payload_key:'url',canonical:'https://www.youtube.com/watch?v=jNQXAC9IVRw'}});
      if (pathname === '/detect') return route.fulfill({json:{ok:false,source:'unsupported',
        note:"That's a YouTube page, not a video. Open the video, then copy the link from the address bar. To follow a channel, add it under Sources."}});
      const responses = {
        '/token':{token:'fixture'}, '/setup/options':{extension:{sentinel_exists:true}}, '/jobs':{ok:true,live_captures:[]},
        '/setup/status':{extension:{seen:false},saves:{count,latest:count?{id:'a',title}:null},ai:{seen:[],detected:{agents:[]}}}
      };
      return route.fulfill({json:responses[pathname] || {ok:true}});
    });
    const fits = async what => assert.ok(await page.locator('.scroll').evaluate(el=>
      el.scrollHeight <= el.clientHeight && el.scrollWidth <= el.clientWidth), what + ' must fit at 640×450');
    await page.goto('http://uoink.test/splash');
    await page.locator('#firstLink').waitFor();
    assert.equal(await page.evaluate(()=>document.activeElement.id), 'firstLink');
    await page.locator('#firstLink').fill('https://www.youtube.com/@channel');
    await page.keyboard.press('Enter');
    await page.locator('#saveError').filter({hasText:'not a video'}).waitFor();
    await page.evaluate(()=>document.fonts.ready);
    await fits('The paste box and its error');
    await page.locator('#firstLink').fill('https://www.youtube.com/watch?v=jNQXAC9IVRw');
    await page.keyboard.press('Enter');
    await page.locator('#savedTitle').filter({hasText:'A long talk title'}).waitFor();
    assert.equal(await page.evaluate(()=>document.activeElement.id), 'saveTitle');
    await fits('The saved result');
    await page.close();
  }
  // Real elements against the shipped selectors: text keeps its menu, controls do not.
  for (const file of ['splash','dashboard']) {
    const page = await browser.newPage();
    const source = readFileSync(new URL(`../../assets/${file}/index.html`, import.meta.url), 'utf8');
    const field = /const TEXT_FIELD = [\s\S]*?;\n/.exec(source.replace(/\r\n/g,'\n'))[0];
    const menu = await page.evaluate(field=>{
      document.body.innerHTML = '<input><input type=url><input type=search><textarea></textarea><div contenteditable><b></b></div>' +
        '<input type=checkbox><input type=radio><button></button><p></p>';
      const selector = new Function(field + 'return TEXT_FIELD')();
      return [...document.querySelectorAll('input,textarea,b,button,p')].map(el=>Boolean(el.closest(selector)));
    }, field);
    assert.deepEqual(menu, [true,true,true,true,true,false,false,false,false], file);
    await page.close();
  }
  console.log('4 splash layout cases and 2 right-click cases passed');
} finally {
  await browser.close();
}

