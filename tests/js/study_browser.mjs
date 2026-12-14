// Product pages and requests stay on the isolated local origin.
import { createRequire } from "node:module";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import assert from "node:assert/strict";
const {origin, width, theme, noteId} = JSON.parse(readFileSync(0,"utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
assert.notEqual(new URL(origin).port, "5179");
const {chromium} = createRequire(import.meta.url)(process.env.UOINK_PLAYWRIGHT_PATH);
if (!existsSync(chromium.executablePath())) process.exit(77);
const browser = await chromium.launch({headless:true, args:["--disable-gpu"]});
const context = await browser.newContext({
  viewport:{width,height:width===320?640:width===390?844:850}, colorScheme:theme,
  permissions:["clipboard-read","clipboard-write"], reducedMotion:"reduce"
});
const page = await context.newPage();
const problems=[], calls=[], submissions=[];
page.setDefaultTimeout(7500);
page.on("pageerror", e=>problems.push(e.message));
page.on("response", res=>{
  const path = new URL(res.url()).pathname;
  if (res.status()>=400 && path.startsWith("/dashboard/")) problems.push(res.status()+" "+path);
});
await page.route("**/*", route=>{
  const req = route.request(), url = new URL(req.url());
  if (url.origin !== origin && url.protocol!=="blob:" && url.protocol!=="data:") {
    problems.push("Offsite request to "+url.hostname);
    return route.abort();
  }
  if (url.pathname==="/extract" && req.method()==="POST") {
    submissions.push(req.postDataJSON());
    // Verify the browser's exact settings without ever starting a download.
    return route.fulfill({status:409,json:{ok:false,code:"capture_policy_conflict",error:"Fixture stopped before fetch."}});
  }
  if (url.pathname==="/workbench") {
    const body = req.postDataJSON();
    calls.push(body.group+"."+body.action);
    if (body.action==="refresh") {
      problems.push("Unrequested external check");
      return route.abort();
    }
  }
  return route.continue();
});
await page.addInitScript(value => localStorage.setItem("uoink.dashboard.theme",value), theme);
const dialog = page.locator("#study");
const panel = page.locator("#studyContent");
const shot = async (name, inspect=true) => {
  await page.evaluate(()=>document.fonts.ready);
  if (process.env.UOINK_QA_OUTPUT) {
    mkdirSync(process.env.UOINK_QA_OUTPUT,{recursive:true});
    await page.screenshot({path:join(process.env.UOINK_QA_OUTPUT,"study-"+width+"-"+name+".png"),animations:"disabled"});
  }
  if (inspect) {
    const frame = await dialog.boundingBox();
    assert.ok(frame && frame.x>=-1 && frame.x+frame.width<=width+1,name+" dialog");
    const excess = await panel.evaluate(n=>n.scrollWidth-n.clientWidth);
    assert.ok(excess<=1,name+" overflows by "+excess);
  }
};
async function inResults(target, name) {
  await dialog.locator(".study-body:not([inert])").waitFor();
  const [area, box] = await Promise.all([panel.boundingBox(), target.first().boundingBox()]);
  assert.ok(box && box.y >= area.y-1 && box.y+box.height <= area.y+area.height+1,
    name+" outside the scroll area "+JSON.stringify({box,area}));
  assert.ok(await target.evaluate(e=>e.closest("#studyContent").contains(document.activeElement)),
    name+" keyboard focus left the results");
}
const open = async name => {
  const start = page.locator('[data-study-open="'+name+'"]:visible').first();
  await start.focus();
  await page.keyboard.press("Enter");
  await dialog.waitFor({state:"visible"});
  assert.equal(await page.evaluate(()=>document.activeElement.id),"studyTitle");
};
const close = async () => {
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
};
const button = name=>dialog.getByRole("button",{name,exact:true});
const read = async text=>dialog.getByText(text,{exact:false}).filter({visible:true}).first().waitFor({state:"visible"});
try {
  await page.goto(origin+"/dashboard#research");
  await page.waitForLoadState("domcontentloaded");
  assert.deepEqual(problems,[]);
  await open("channels");
  await shot("channels-first");
  await dialog.locator("#channelShelf").fill("Cameras");
  await button("Save snapshot").click();
  await read("6 new observations");
  await button("View report").click();
  await read("How to photograph a lighthouse");
  await shot("channels");
  await inResults(dialog.locator(".study-bars").first(), "views comparison");
  assert.equal(await button("Update report").count(), 1);
  assert.ok(calls.includes("channels.snapshot") && calls.includes("channels.report"));
  await button("View history").first().click();
  await dialog.getByText("Capture",{exact:true}).waitFor({state:"visible"});
  await read("2,080 views · 96 h after upload");
  await shot("timeline");
  await button("Back to comparison").click();
  await dialog.locator("#channelView").selectOption("questions");
  await read("Which camera do you use?");
  await shot("questions");
  await close();

  await open("script");
  await dialog.locator("#scriptText").fill('“What makes a lighthouse blink?” https://youtu.be/reel0000006?t=0s');
  await button("Check wording").click();
  await read("Wording matches");
  await read("Saved captions");
  await read("Skipped 1 source with no timed text");
  assert.doesNotMatch(await panel.innerText(),/Check the time|Check the source/);
  await shot("script");
  await inResults(dialog.locator(".study-passage blockquote").first(), "matching words");
  await button("Copy with source").click();
  const quote = await page.evaluate(()=>navigator.clipboard.readText());
  assert.match(quote,/lighthouse blink/);
  assert.match(quote,/reel0000006/);
  const jump = dialog.getByRole("link",{name:"Read at 0:02"});
  await jump.click();
  const tools = page.locator("#studyReaderTools");
  await tools.getByRole("button",{name:"Back to check a script"}).waitFor();
  await page.locator(".reader-para.is-current mark",{hasText:"lighthouse blink"}).waitFor();
  assert.equal(new URL(page.url()).hash,"#item/reel0000006?t=2.25");
  await tools.getByRole("button",{name:"Back to check a script"}).click();
  await inResults(jump, "original result on return");
  assert.ok(await jump.evaluate(el=>document.activeElement===el));
  await close();
  await open("highlights");
  const sheet = dialog.locator(".study-sheet");
  await sheet.evaluate(el=>el.decode());
  assert.equal(await sheet.evaluate(el=>el.naturalWidth),320);
  assert.equal(await dialog.getByRole("link",{name:"Save image"}).getAttribute("download"), "highlights.jpg");
  await dialog.getByRole("link",{name:/0:08 .* Replay peak/}).click();
  await page.locator(".reader-para.is-current mark",{hasText:"Sample Voucher"}).waitFor();
  await open("sponsors");
  await read("Ads - why they work");
  await button("Keep chapter").click();
  await button("Skip chapter again").waitFor();
  await shot("sponsor-kept");
  await close();
  await open("sponsors");
  await button("Skip chapter again").click();
  await button("Keep chapter").waitFor();
  await button("Look for disclosures").click();
  await button("Review").click();
  assert.equal(await panel.locator("#sponsorFrom").inputValue(),"0:08");
  assert.equal(await panel.locator("#sponsorTo").inputValue(),"0:14");
  await panel.locator("#sponsorTo").fill("0:03");
  await button("Save tag").click();
  await read("a later end");
  await panel.locator("#sponsorTo").fill("0:14");
  await button("Save tag").click();
  await read("Tag saved.");
  await shot("sponsor-tag");
  await button("Remove").click();
  await read("Removed the manual tag.");
  for (const action of ["dismiss","restore","suggest","add","delete"]) assert.ok(calls.includes("sponsors."+action));
  await close();
  await page.locator("[data-tab-button=research]").click();

  await open("coverage");
  await dialog.locator("#coverageShelf").fill("Cameras");
  await dialog.locator("#coverageBasis").selectOption("digest");
  const files = dialog.locator("#coverageFile");
  const beforeFile = calls.filter(c=>c==="review.coverage").length;
  for (const line of [
    '{"item_id":"reel0000001","item_id":"reel0000002"}',
    String.raw`{"item_id":"reel0000001","\u0069tem_id":"reel0000002"}`,
    '{"item_id":"reel0000001","video_id":"reel0000002"}',
    '{"item_id":"reel0000001","metadata":{"id":1,"id":2}}',
    '{"item_id":"reel0000001","deep":'+"[".repeat(128)+"0"+"]".repeat(128)+"}",
  ]) {
    await files.setInputFiles({name:"ids.jsonl", mimeType:"application/jsonl", buffer:Buffer.from(line)});
    await button("Check coverage").click();
    await dialog.locator(".study-body:not([inert])").waitFor();
    assert.equal(calls.filter(c=>c==="review.coverage").length, beforeFile, "ambiguous IDs sent to the helper");
    assert.match(await dialog.locator("#studyStatus").innerText(), /finished Uoink index/);
  }
  const exportIndex = {version:1,complete:true,format:"pack",items:[
    {item_id:"reel0000006",status:"skipped"},
    {item_id:"reel0000002",status:"exported",title:'A literal "item_id": {…}'}
  ]};
  await files.setInputFiles({name:"index.json", mimeType:"application/json", buffer:Buffer.from(JSON.stringify(exportIndex))});
  await button("Check coverage").click();
  await dialog.locator(".study-body:not([inert])").waitFor();
  assert.equal(await panel.getByRole("checkbox",{name:/^Get passage for/}).count(),5);
  await dialog.locator("#coverageIds").fill("reel0000001\nreel0000002\nreel0000003\nreel0000004\nreel0000005");
  await button("Check coverage").click();
  await dialog.locator(".study-source-row").filter({hasText:"How to photograph a lighthouse"})
    .getByText("Missing from the list", {exact:true}).waitFor({state:"visible"});
  assert.equal(await panel.getByRole("checkbox",{name:/^Get passage for/}).count(),1);
  await shot("coverage");
  await inResults(dialog.getByRole("checkbox",{name:/Get passage for How to photograph/}), "missing source action");
  const choice=dialog.getByRole("checkbox",{name:/Get passage for How to photograph/});
  await choice.check();
  await button("Preview selection").click();
  await read("Before you continue");
  await button("Get saved passages").click();
  await read("Selection results");
  await shot("repaired");
  await inResults(dialog.locator(".study-passage blockquote").first(), "recovered words");
  assert.equal(await choice.isChecked(),false);
  assert.match(await dialog.locator(".study-passage blockquote").first().innerText(), /lighthouse blink/);
  assert.ok(calls.includes("review.repair"));
  await close();

  const tab = name=>page.locator("[data-tab-button="+name+"]").click();
  const text = '“What makes a lighthouse blink?” https://youtu.be/reel0000006?t=0s';
  await page.evaluate(id=>{location.hash="#item/"+id;},noteId);
  await tools.locator('[data-study-from="note"]').waitFor();
  await open("script");
  await dialog.locator(".study-body:not([inert])").waitFor();
  assert.equal(await panel.locator("#scriptText").inputValue(),text);
  assert.ok(calls.includes("review.note"));
  await button("Check wording").click();
  await read("Wording matches");
  await close();

  await tab("writing");
  await page.locator("#editWritingDraft").click();
  const draft = page.locator("[data-thread-text]").first();
  const writing = text+"\n\n[B-roll] A quiet harbor.";
  await draft.fill(writing);
  await open("script");
  assert.equal(await panel.locator("#scriptText").inputValue(),writing);
  await panel.locator("#scriptText").fill(text+"\npassword: example-for-redaction");
  await button("Check wording").click();
  await read("This line looks private.");
  assert.doesNotMatch(await panel.innerText(), /example-for-redaction/);
  await close();
  assert.equal(await draft.inputValue(),writing,"Script checks must not edit the draft");

  await tab("settings");
  await open("doctor");
  await read("Isolated profile");
  await read("Setup checks don’t open the credential store.");
  assert.match(await panel.innerText(),/ran uoink_cli\.py --help/);
  assert.match(await panel.innerText(),/current index opened read-only/);
  assert.match(await panel.innerText(),/Writable by this process/);
  await shot("doctor");
  await button("Run again").click();
  await dialog.locator(".study-body:not([inert])").waitFor();
  assert.equal(calls.filter(k=>k==="system.doctor").length,2);
  await close();

  await tab("library");
  const search = page.locator("#searchInput");
  await search.fill("voucher");
  await page.waitForFunction(()=>document.querySelectorAll("#libraryGrid .card-match").length===6);
  const filters = page.locator("#libraryMoreFilters");
  if (!await filters.evaluate(el=>el.open)) await filters.locator("summary").click();
  await page.locator("#sponsorFilter").selectOption("skip");
  await page.locator("#sponsorSearchStatus",{hasText:"tagged line skipped"}).waitFor();
  assert.equal(await page.locator("#libraryGrid .card-match").count(),6);
  await search.fill("begins");
  await page.waitForFunction(()=>!state.loading && state.filters.q==="begins" &&
    document.querySelectorAll("#libraryGrid .card-match").length===5);
  assert.equal(await page.locator('[data-card-id="reel0000006"]').count(),0);
  await page.locator("#sponsorFilter").selectOption("");
  await page.locator('#libraryGrid [data-card-id="reel0000006"]').first().waitFor();
  assert.equal(await page.locator("#libraryGrid .card-match").count(),6);
  await search.fill("https://youtu.be/paste000001");
  const video = page.locator("#libraryVideoOptionsMode");
  await video.selectOption("captions");
  await page.locator("#libraryVideoOptionsOriginal").check();
  assert.equal(await page.locator("#libraryVideoOptionsSheet").isVisible(),false);
  assert.match(await page.locator("#libraryVideoOptionsHelp").innerText(), /No video, audio or local transcription/);
  await shot("caption-options",false);
  const submit = selector=>Promise.all([
    page.waitForResponse(res=>new URL(res.url()).pathname==="/extract"),
    page.locator(selector).click()
  ]);
  await submit("#libraryCaptureButton");
  await page.locator("#libraryVideoOptions").waitFor({state:"hidden"});
  assert.equal(submissions.length,1);
  assert.equal(submissions[0].detail,"captions");
  assert.equal(submissions[0].original_language,true);
  assert.ok(!submissions[0].highlights);

  await tab("sources");
  const source = page.locator("#universalCaptureInput");
  await source.fill("https://youtu.be/paste000002");
  const original = page.locator("#sourceVideoOptionsOriginal");
  const highlights = page.locator("#sourceVideoOptionsSheet");
  await highlights.waitFor();
  assert.equal(await original.isChecked(),false);
  await original.check();
  await highlights.check();
  assert.match(await page.locator("#sourceVideoOptionsHelp").innerText(), /silent/);
  await source.fill("https://youtu.be/paste000003");
  await page.waitForFunction(()=>!document.getElementById("sourceVideoOptionsOriginal").checked);
  await highlights.waitFor();
  assert.equal(await highlights.isChecked(),false,"A second link inherited the first link's settings");
  await highlights.check();
  await shot("highlight-options",false);
  await submit("#universalCaptureButton");
  assert.equal(submissions.length,2);
  assert.ok(submissions[1].url.includes("paste000003"));
  assert.equal(submissions[1].highlights,true);
  assert.ok(!submissions[1].original_language && !submissions[1].detail);

  // A Short and its watch link share a library ID. Only the Short link supplies the format.
  const shortUrl = "https://www.youtube.com/shorts/paste000004";
  const submittedShort = "https://m.youtube.com/shorts/paste000004?si=unused&v=other000001";
  await source.fill(submittedShort);
  await highlights.waitFor();
  await submit("#universalCaptureButton");
  await tab("library");
  await search.fill(submittedShort);
  await video.selectOption("captions");
  await submit("#libraryCaptureButton");
  assert.deepEqual(submissions.slice(2).map(entry=>entry.url),[shortUrl,shortUrl]);
  assert.equal(submissions[3].detail,"captions");
  await search.fill(shortUrl+"?t=55s&si=unused");
  await video.selectOption("full");
  await submit("#libraryCaptureButton");
  await tab("sources");
  await source.fill("https://youtu.be/paste000005?start=1m4s&si=unused");
  await highlights.waitFor();
  await submit("#universalCaptureButton");
  assert.deepEqual(submissions.slice(4).map(entry=>entry.url),[
    shortUrl+"?t=55s","https://www.youtube.com/watch?v=paste000005&start=1m4s"
  ]);
  assert.deepEqual(problems,[]);
} catch (error) {
  await shot("error",false).catch(()=>{});
  console.error({problems,calls,hash:new URL(page.url()).hash,info:(await dialog.innerText().catch(()=>"")).slice(0,1250)});
  throw error;
} finally {
  await browser.close();
}
