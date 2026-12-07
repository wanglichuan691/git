// Run against an isolated TinyDrive + AI service with LibreOffice installed.
// Uses tests/office_fixtures.py; TINYDRIVE_PYTHON can select a Python with docx/openpyxl.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = process.env.TINYDRIVE_URL || 'http://127.0.0.1:9000';
const fixtureDir = fs.mkdtempSync(path.join(os.tmpdir(), 'td-office-browser-'));
let passed = 0;
async function check(label, run) { await run(); console.log(`ok ${++passed} - ${label}`); }

(async () => {
  const venvPython = path.resolve(__dirname, '../ai_service/venv/bin/python');
  const python = process.env.TINYDRIVE_PYTHON || (fs.existsSync(venvPython) ? venvPython : 'python3');
  execFileSync(python, [path.join(__dirname, 'office_fixtures.py'), fixtureDir]);
  const browser = await chromium.launch({headless:true,
    ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}),
    args:['--no-sandbox']});
  const page = await browser.newPage();
  page.setDefaultTimeout(20000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const row = name => page.locator('#fileRows .tr').filter({has:page.getByText(name, {exact:true})});
  const ready = async () => { await page.waitForFunction(() => !driveState.loading && !uploading); };
  const previewPath = id => `/api/items/${id}/content`;
  let token;
  try {
    const credentials = {username:`office_${Date.now().toString(36)}`,password:'office-browser-test-pass'};
    assert.equal((await page.request.post(`${base}/api/register`, {data:credentials})).status(),201);
    const login = await page.request.post(`${base}/api/login`, {data:credentials});
    token = (await login.json()).token;
    await page.goto(base);
    await page.evaluate(value => localStorage.setItem('tinydrive_token', value), token);
    await page.reload();
    await page.waitForSelector('.signed-in');
    await ready();
    const files = new Map();
    for (const name of fs.readdirSync(fixtureDir)) {
      await check(`${name}: upload, convert to PDF, reuse cache, download original`, async () => {
        await page.locator('#fileInput').setInputFiles(path.join(fixtureDir,name));
        await page.locator('#uploadBtn').click();
        await ready();
        const id = await row(name).getAttribute('data-id');
        files.set(name,id);
        await row(name).locator('[data-act=preview]').click();
        await page.waitForSelector('#pvBody iframe', {timeout:100000});
        const pdf = await page.evaluate(async () => {
          const response = await fetch(document.querySelector('#pvBody iframe').src);
          const bytes = new Uint8Array(await response.arrayBuffer());
          return {type:response.headers.get('content-type'),header:String.fromCharCode(...bytes.slice(0,5)),size:bytes.length};
        });
        assert.equal(pdf.type,'application/pdf');
        assert.equal(pdf.header,'%PDF-');
        assert.ok(pdf.size > 100);
        const cached = await page.request.get(base+previewPath(id), {headers:{Authorization:`Bearer ${token}`}});
        assert.equal(cached.status(),200);
        assert.equal((await cached.body()).length,pdf.size);
        const [download] = await Promise.all([
          page.waitForEvent('download'), page.locator('#pvDownload').click()
        ]);
        assert.equal(download.suggestedFilename(),name);
        assert.deepEqual(fs.readFileSync(await download.path()),fs.readFileSync(path.join(fixtureDir,name)));
        await page.locator('#pvClose').click();
      });
    }
    const [documentName,id] = files.entries().next().value;
    const contentUrl = base+previewPath(id);
    await check('queued conversion shows progress and completes in the preview drawer', async () => {
      let requests = 0;
      await page.route(contentUrl, route => ++requests === 1
        ? route.fulfill({status:202,contentType:'application/json',body:'{"status":"queued"}'})
        : route.continue());
      await row(documentName).locator('[data-act=preview]').click();
      await page.waitForFunction(() => document.getElementById('pvBody').textContent.includes('排队转换'));
      await page.waitForSelector('#pvBody iframe');
      assert.ok(requests >= 2);
      await page.locator('#pvClose').click();
      await page.unroute(contentUrl);
    });
    await check('conversion failure offers retry and retry explicitly restarts the conversion', async () => {
      await page.route(`${contentUrl}*`, route => new URL(route.request().url()).searchParams.get('retry') === '1'
        ? route.continue()
        : route.fulfill({status:504,contentType:'application/json',body:'{"error":"Office 转换超时，请重试或下载查看"}'}));
      await row(documentName).locator('[data-act=preview]').click();
      await page.waitForSelector('#previewRetry');
      assert.match(await page.locator('#pvBody').innerText(),/转换超时/);
      const retried = page.waitForRequest(request => request.url() === `${contentUrl}?retry=1`);
      await page.locator('#previewRetry').click();
      await retried;
      await page.waitForSelector('#pvBody iframe');
      await page.locator('#pvClose').click();
      await page.unroute(`${contentUrl}*`);
    });
    await check('closing a queued preview stops polling and leaves the next preview intact', async () => {
      let requests = 0;
      await page.route(contentUrl, route => {
        requests++;
        return route.fulfill({status:202,contentType:'application/json',body:'{"status":"converting"}'});
      });
      await row(documentName).locator('[data-act=preview]').click();
      await page.waitForFunction(() => document.getElementById('pvBody').textContent.includes('正在生成'));
      await page.locator('#pvClose').click();
      const closedAt = requests;
      const otherName = [...files.keys()][1];
      await row(otherName).locator('[data-act=preview]').click();
      await page.waitForSelector('#pvBody iframe');
      await page.waitForTimeout(1200);
      assert.equal(requests,closedAt);
      assert.equal(await page.locator('#pvName').textContent(),otherName);
      await page.locator('#pvClose').click();
      await page.unroute(contentUrl);
    });
    await check('corrupt Office input reports an error while retaining the original download', async () => {
      await page.locator('#fileInput').setInputFiles({name:'broken.docx',mimeType:'application/octet-stream',buffer:Buffer.from('invalid office document')});
      await page.locator('#uploadBtn').click();
      await ready();
      await row('broken.docx').locator('[data-act=preview]').click();
      await page.waitForSelector('#previewRetry');
      assert.match(await page.locator('#pvBody').innerText(),/文档|损坏/);
      assert.equal(await page.locator('#pvBody iframe').count(),0);
      const [download] = await Promise.all([page.waitForEvent('download'),page.locator('#pvDownload').click()]);
      assert.equal(fs.readFileSync(await download.path(),'utf8'),'invalid office document');
    });
    assert.deepEqual(errors,[]);
    console.log(`Passed ${passed} Office browser scenarios; no uncaught page errors.`);
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1;})
  .finally(() => fs.rmSync(fixtureDir,{recursive:true,force:true}));
