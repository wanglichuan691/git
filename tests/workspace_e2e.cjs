// Real browser regression. Install Playwright outside the repo if desired:
// PLAYWRIGHT_MODULE=/path/to/playwright TINYDRIVE_URL=http://localhost:9000 node tests/workspace_e2e.cjs
const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = process.env.TINYDRIVE_URL || 'http://127.0.0.1:9000';
const name = `ui_${Date.now().toString(36)}`;
const password = 'browser-integration-pass';
let passed = 0;
async function check(label, run) { await run(); passed++; console.log(`ok ${passed} - ${label}`); }
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}),args:['--no-sandbox']});
  const context = await browser.newContext({timezoneId:'Asia/Shanghai'});
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('dialog', dialog => dialog.accept());
  const ready = async () => {await page.waitForFunction(() => !driveState.loading); await page.waitForTimeout(80);};
  const row = text => page.locator('#fileRows .tr').filter({has:page.locator('.fname').filter({hasText:text})});
  const menu = async (text, action) => {await row(text).locator('[data-act=more]').click();await page.locator(`#ctxMenu [data-c=${action}]`).click();};
  const modal = async () => {await page.locator('#modalOk').click();await page.waitForFunction(() => !document.getElementById('modal').classList.contains('on'));await ready();};
  try {
    await check('register and log in through the page', async () => {
      await page.goto(base);await page.locator('#username').fill(name);await page.locator('#password').fill(password);
      await page.getByRole('button',{name:'注册',exact:true}).click();await page.waitForFunction(() => document.getElementById('msg').textContent.includes('注册成功'));
      await page.getByRole('button',{name:'登录',exact:true}).click();await page.waitForSelector('.signed-in');await ready();
      assert.equal(await page.locator('#who').textContent(),name);
    });
    let folderId, childId, fileId, shareUrl;
    await check('create nested folders and keep tree folding separate from navigation', async () => {
      await page.locator('#newFolderBtn').click();await page.locator('#nfInput').fill('项目资料');await modal();
      folderId=await row('项目资料').getAttribute('data-id');
      await row('项目资料').locator('[data-open]').click();await ready();
      await page.locator('#newFolderBtn').click();await page.locator('#nfInput').fill('设计稿');await modal();
      childId=await row('设计稿').getAttribute('data-id');
      await page.locator('#crumbs [data-id=root]').click();await ready();
      if (await page.locator(`#tree [data-enter="${childId}"]`).count()) await page.locator(`#tree [data-caret="${folderId}"]`).click();
      await page.locator(`#tree [data-caret="${folderId}"]`).click();
      assert.equal(await page.locator('#crumbs').innerText(),'全部文件');
      assert.equal(await page.locator(`#tree [data-enter="${childId}"]`).count(),1);
      await page.locator(`#tree [data-caret="${folderId}"]`).click();
      assert.equal(await page.locator(`#tree [data-enter="${childId}"]`).count(),0);
    });
    await check('upload to an explicit destination while staying in root', async () => {
      await page.locator('#uploadTarget').selectOption(childId);
      await page.locator('#fileInput').setInputFiles({name:'会议记录.md',mimeType:'text/markdown',buffer:Buffer.from('# 真实会议\n项目计划：下周完成接口联调，确认发布流程。')});
      await page.locator('#uploadBtn').click();await page.waitForFunction(() => !uploading);await ready();
      assert.equal(await row('会议记录.md').count(),0);
      await page.locator('#qInput').fill('会议');await page.waitForTimeout(450);await ready();
      assert.match(await row('会议记录.md').innerText(),/项目资料 \/ 设计稿/);
      fileId=await row('会议记录.md').getAttribute('data-id');
      await row('会议记录.md').locator('[data-open]').click();await ready();
      assert.match(await page.locator('#crumbs').innerText(),/设计稿/);
      assert.equal(await page.locator('#uploadTarget').inputValue(),childId);
    });
    await check('preview, download and rename real uploaded content', async () => {
      await row('会议记录.md').locator('[data-act=preview]').click();await page.waitForSelector('#pvBody .md h1');
      assert.equal(await page.locator('#pvBody h1').textContent(),'真实会议');
      const download=page.waitForEvent('download');await page.locator('#pvDownload').click();assert.equal((await download).suggestedFilename(),'会议记录.md');
      await page.locator('#pvRename').click();await page.locator('#rnInput').fill('联调记录.md');await modal();
      assert.equal(await page.locator('#pvName').textContent(),'联调记录.md');await page.locator('#pvClose').click();
      assert.equal(await row('联调记录.md').count(),1);
    });
    await check('switch grid/list and apply type and sort controls', async () => {
      await page.locator('#viewSeg [data-v=grid]').click();assert.equal(await page.locator('#gridWrap .card').count(),1);
      await page.locator('#viewSeg [data-v=list]').click();await page.locator('#typeSel').selectOption('image');await ready();assert.equal(await page.locator('#fileRows .tr').count(),0);
      await page.locator('#typeSel').selectOption('all');await ready();await page.locator('#sortSel').selectOption('size');await ready();await page.locator('#sortDirBtn').click();await ready();
      assert.equal(await row('联调记录.md').count(),1);
    });
    await check('create a share and unlock it in an independent visitor page', async () => {
      await row('联调记录.md').locator('[data-act=share]').click();await page.locator('#shCode').fill('AB12');await page.locator('#shPerm [data-v=write]').click();
      await page.locator('#modalOk').click();await page.waitForSelector('#shUrl');shareUrl=await page.locator('#shUrl').inputValue();await page.locator('#modalOk').click();
      const visitor=await browser.newPage();await visitor.goto(shareUrl);await visitor.waitForSelector('#unlock:not([hidden])');
      await visitor.locator('#code').fill('ZZ99');await visitor.locator('#unlock button').click();await visitor.waitForTimeout(150);assert.equal(await visitor.locator('#files .file').count(),0);
      await visitor.locator('#code').fill('AB12');await visitor.locator('#unlock button').click();await visitor.waitForSelector('#files .file');
      await visitor.getByRole('button',{name:'编辑文本'}).click();await visitor.waitForSelector('#editor:not([hidden])');await visitor.locator('#text').fill('# 访客编辑\n修改已落盘');await visitor.locator('#save').click();await visitor.waitForFunction(() => document.getElementById('status').textContent.includes('修改已保存'));
      await visitor.reload();await visitor.waitForSelector('#unlock:not([hidden])');await visitor.locator('#code').fill('AB12');await visitor.locator('#unlock button').click();await visitor.waitForSelector('#files .file');
      await visitor.getByRole('button',{name:'编辑文本'}).click();await visitor.waitForSelector('#editor:not([hidden])');assert.match(await visitor.locator('#text').inputValue(),/修改已落盘/);await visitor.close();
      await row('联调记录.md').locator('[data-act=preview]').click();await page.waitForSelector('#pvBody .md h1');assert.equal(await page.locator('#pvBody h1').textContent(),'访客编辑');await page.locator('#pvClose').click();
    });
    await check('my shares refresh and cancellation revoke the public URL', async () => {
      await page.locator('[data-nav=shares]').click();await page.locator('#toSharesList').click();await ready();assert.match(await page.locator('#shareRows').innerText(),/联调记录/);
      await page.locator('#shareRows [data-sact=cancel]').click();await modal();assert.match(await page.locator('#shareRows').innerText(),/已取消/);
      assert.equal((await page.request.get(shareUrl+'/info?code=AB12')).status(),404);
      await page.locator('#globalBack').click();await ready();
    });
    await check('move, delete and restore the actual file', async () => {
      await menu('联调记录.md','move');await page.locator('#mvSel').selectOption('root');await modal();assert.equal(await row('联调记录.md').count(),0);
      await page.locator('#crumbs [data-id=root]').click();await ready();await menu('联调记录.md','delete');await modal();assert.equal(await row('联调记录.md').count(),0);
      await page.locator('[data-nav=trash]').click();assert.match(await page.locator('#trashRows').innerText(),/联调记录/);
      await page.locator('#trashRows [data-tact=restore]').click();await ready();assert.equal(await page.locator('#trashRows .tr').count(),0);
      await page.locator('#globalBack').click();assert.equal(await row('联调记录.md').count(),1);
    });
    await check('failed upload retains the chosen file and retry succeeds', async () => {
      await page.route('**/api/files/check',route=>route.fulfill({status:500,contentType:'application/json',body:'{"error":"测试上传失败"}'}));
      await page.locator('#fileInput').setInputFiles({name:'retry.txt',mimeType:'text/plain',buffer:Buffer.from('retry persisted')});await page.locator('#uploadBtn').click();await page.waitForFunction(() => !uploading);
      assert.equal(await page.locator('#fileInput').evaluate(input=>input.files.length),1);
      await page.unroute('**/api/files/check');await page.locator('#uploadBtn').click();await page.waitForFunction(() => !uploading);await ready();assert.equal(await row('retry.txt').count(),1);
    });
    await check('duplicate upload supports renaming', async () => {
      await page.locator('#fileInput').setInputFiles({name:'retry.txt',mimeType:'text/plain',buffer:Buffer.from('new content')});await page.locator('#uploadBtn').click();await page.waitForSelector('#uploadRename');await page.locator('#uploadRename').fill('retry-renamed.txt');await page.locator('#modalOk').click();await page.waitForFunction(() => !uploading);await ready();assert.equal(await row('retry-renamed.txt').count(),1);
    });
    await check('duplicate overwrite preserves the previous content in trash', async () => {
      await page.locator('#fileInput').setInputFiles({name:'retry.txt',mimeType:'text/plain',buffer:Buffer.from('overwritten through the UI')});await page.locator('#uploadBtn').click();await page.waitForSelector('#uploadOverwrite');await page.locator('#uploadOverwrite').check();await page.locator('#modalOk').click();await page.waitForFunction(()=>!uploading);await ready();
      await row('retry.txt').locator('[data-act=preview]').click();await page.waitForSelector('#pvBody .code-wrap');assert.match(await page.locator('#pvBody').innerText(),/overwritten through the UI/);await page.locator('#pvClose').click();
      await page.locator('[data-nav=trash]').click();assert.match(await page.locator('#trashRows').innerText(),/retry.txt/);await page.locator('#emptyTrashBtn').click();await modal();assert.equal(await page.locator('#trashRows .tr').count(),0);await page.locator('#globalBack').click();
    });
    await check('network errors display a working retry control', async () => {
      await context.setOffline(true);await page.locator('#sortDirBtn').click();await page.waitForSelector('#workspaceStatus button');assert.match(await page.locator('#workspaceStatus').innerText(),/网络/);
      await context.setOffline(false);await page.locator('#workspaceStatus button').click();await ready();assert.equal(await row('retry.txt').count(),1);
    });
    await check('a late search response cannot overwrite the latest results', async () => {
      await page.route('**/api/items?**', async route => {
        if (new URL(route.request().url()).searchParams.get('q') === 'retry') await new Promise(resolve=>setTimeout(resolve,900));
        await route.continue();
      });
      await page.locator('#qInput').fill('retry');await page.waitForTimeout(350);await page.locator('#qInput').fill('联调');await page.waitForTimeout(1500);await ready();
      assert.equal(await row('联调记录.md').count(),1);assert.equal(await row('retry.txt').count(),0);
      await page.unroute('**/api/items?**');await page.locator('#clearQ').click();await ready();
    });
    await check('large upload resumes missing chunks after a browser reload', async () => {
      const content=Buffer.alloc(9*1024*1024+17,77);
      require('node:crypto').randomBytes(32).copy(content);
      await page.route('**/api/uploads/*/chunks/1',route=>route.fulfill({status:400,contentType:'application/json',body:'{"error":"测试中断"}'}));
      await page.locator('#fileInput').setInputFiles({name:'resume.bin',mimeType:'application/octet-stream',buffer:content});await page.locator('#uploadBtn').click();await page.waitForFunction(()=>!uploading);
      assert.equal(await page.locator('#fileInput').evaluate(input=>input.files.length),1);
      await page.unroute('**/api/uploads/*/chunks/1');await page.reload();await page.waitForSelector('.signed-in');await ready();
      const sent=[];const record=request=>{if(request.method()==='PUT' && /\/chunks\/\d+$/.test(request.url()))sent.push(Number(request.url().split('/').pop()));};page.on('request',record);
      await page.locator('#fileInput').setInputFiles({name:'resume.bin',mimeType:'application/octet-stream',buffer:content});await page.locator('#uploadBtn').click();await page.waitForFunction(()=>!uploading);await ready();page.off('request',record);
      assert.deepEqual(sent,[1,2]);assert.equal(await row('resume.bin').count(),1);
    });
    await check('image preview errors stop loading and can be retried', async () => {
      await page.locator('#fileInput').setInputFiles({name:'pixel.PNG',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII=','base64')});await page.locator('#uploadBtn').click();await page.waitForFunction(() => !uploading);await ready();
      await page.route('**/api/items/*/content',route=>route.fulfill({status:500,contentType:'application/json',body:'{"error":"测试预览失败"}'}));await row('pixel.PNG').locator('[data-act=preview]').click();await page.waitForSelector('#previewRetry');
      await page.unroute('**/api/items/*/content');await page.locator('#previewRetry').click();await page.waitForSelector('#pvBody img');await page.waitForFunction(()=>document.querySelector('#pvBody img').naturalWidth===1);await page.locator('#pvClose').click();
    });
    await check('AI file analysis confirms tags and conversation survives reload', async () => {
      await row('联调记录.md').locator('[data-act=ask]').click();await page.waitForSelector('#view-chat.is-active');await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);
      await page.locator('#assistantPrompts button').filter({hasText:'摘要'}).click();await page.waitForFunction(()=>assistantRun===null && assistantOperation===null,{},{timeout:30000});assert.match(await page.locator('#assistantChat').innerText(),/摘要/);
      await page.locator('#assistantPrompts [data-analysis=keywords]').click();await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);assert.match(await page.locator('#assistantChat').innerText(),/关键词/);
      await page.locator('#assistantPrompts [data-analysis=labels]').click();await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);await page.locator('.assistant-tags input:not(:disabled)').first().check();await page.getByRole('button',{name:'确认所选标签'}).click();await page.waitForFunction(()=>document.querySelector('.assistant-tag-note')?.textContent.includes('已确认'));
      await page.reload();await page.waitForSelector('.signed-in');await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);assert.match(await page.locator('#assistantChat').innerText(),/摘要/);
      await page.locator('#openDrawerBtn2').click();await page.locator('#clearChatBtn').click();await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/摘要：/);
      await page.locator('#drawerClose').click();await page.locator('#assistantDelete').click();await page.waitForFunction(()=>assistantRun===null && assistantOperation===null);assert.equal(await page.locator('#sessList .sess').count(),0);
    });
    await check('logout clears session and re-login retains stored files', async () => {
      await page.locator('#logoutBtn').click();await page.waitForSelector('#auth:not([hidden])');assert.equal(await page.evaluate(()=>localStorage.getItem('tinydrive_token')),null);
      await page.locator('#username').fill(name);await page.locator('#password').fill(password);await page.getByRole('button',{name:'登录',exact:true}).click();await page.waitForSelector('.signed-in');await ready();assert.equal(await row('retry-renamed.txt').count(),1);
    });
    await check('an expired session returns to login and clears cached data', async () => {
      await page.evaluate(()=>localStorage.setItem('tinydrive_token','expired-token'));await page.reload();await page.waitForSelector('#auth:not([hidden])');assert.equal(await page.evaluate(()=>localStorage.getItem('tinydrive_token')),null);assert.equal(await page.locator('#fileRows .tr').count(),0);
    });
    assert.deepEqual(errors,[]);
    console.log(`Passed ${passed} browser scenarios; no uncaught page errors.`);
  } catch(error) {
    console.error("UI state:", await page.locator('#msg').textContent());
    await page.screenshot({path:process.env.TINYDRIVE_SCREENSHOT || '/tmp/tinydrive-e2e-failure.png',fullPage:true});
    throw error;
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
