// Render the five-app failure state in the Windows webview's client dimensions.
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
  console.log('2 splash layout cases passed');
} finally {
  await browser.close();
}

