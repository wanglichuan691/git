// Exercise the actual vendored renderer in Chromium, without a model or user data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../web');
const files = ['vendor/marked.js','vendor/purify.min.js','vendor/highlight.min.js','vendor/katex/katex.min.js','chat-renderer.js'];
const server = http.createServer((request,response) => {
  const url = new URL(request.url, 'http://localhost');
  if (url.pathname === '/') {
    const head = fs.readFileSync(path.join(root,'index.html'),'utf8').split('<head>')[1].split('</head>')[0]
      .replace(/<link[^>]+https:[^>]+>/g,'');
    response.setHeader('Content-Type','text/html; charset=utf-8');
    response.end(`<!doctype html><html><head>${head}<link rel="stylesheet" href="/chat.css"></head><body>
      <main style="max-width:920px;margin:20px auto;padding:12px"><div class="msgs" id="messages"></div></main>
      ${files.map(file=>`<script src="/${file}"></script>`).join('')}</body></html>`);
    return;
  }
  const file = path.resolve(root, '.'+decodeURIComponent(url.pathname));
  if (!file.startsWith(root+path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
    response.writeHead(404);response.end();return;
  }
  response.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':file.endsWith('.woff2')?'font/woff2':'application/octet-stream');
  response.end(fs.readFileSync(file));
});
let passed = 0;
async function check(label, work) {await work();console.log(`ok ${++passed} - ${label}`);}
(async()=>{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({headless:true,
    ...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox']});
  const context = await browser.newContext({permissions:['clipboard-read','clipboard-write']});
  const page = await context.newPage();
  const errors = [], failed = [];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('response',response=>{if(response.status()>=400)failed.push(response.url());});
  await page.goto(base);
  await page.waitForFunction(()=>window.TinyChat);
  const render = async text => page.evaluate(text=>{
    document.getElementById('messages').replaceChildren();
    const wrapper=document.createElement('div');wrapper.className='msg';
    const message=document.createElement('div');message.className='bubble assistant-message';message.id='answer';
    wrapper.append(message);document.getElementById('messages').append(wrapper);
    TinyChat.render(message,text);
  },text);
  try {
    await check('headings, model-spaced bold, lists, tables and inline code have real markup',async()=>{
      await render('# 排版检查\n\n**吃的（按优先级排） **\n\n- 老火锅\n- 烤鱼\n\n1. 经典款\n2. 舒服款\n\n使用 `tree.py`，**加粗**、*斜体*和~~删除~~。\n\n| 名称 | 数量 |\n| --- | ---: |\n| 星星 | 5 |');
      assert.equal(await page.locator('#answer h1').innerText(),'排版检查');
      assert.match(await page.locator('#answer strong').first().innerText(),/吃的/);
      assert.equal(await page.locator('#answer ul>li').count(),2);
      assert.equal(await page.locator('#answer ol>li').count(),2);
      assert.equal(await page.locator('#answer code').innerText(),'tree.py');
      assert.equal(await page.locator('#answer table tbody tr').count(),1);
    });
    const code='import numpy as np\n\nfor i in range(3):\n    print("<script>alert(1)</script>", i)';
    await check('code blocks show language, preserve indentation, highlight and copy exact text',async()=>{
      await render('**依赖： **\n```bash\npip install numpy matplotlib\n```\n\n**代码（保存为 `tree.py`）： **\n```python\n'+code+'\n```');
      assert.equal(await page.locator('.chat-code').count(),2);
      assert.equal(await page.locator('.chat-code-language').last().innerText(),'python');
      assert.equal(await page.locator('.chat-code code').last().textContent(),code);
      assert.ok(await page.locator('.chat-code code .hljs-keyword').count()>0);
      await page.locator('.chat-code-copy').last().click();
      assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),code);
      assert.equal(await page.locator('.chat-code-copy').last().innerText(),'已复制');
      assert.equal(await page.locator('#answer script').count(),0);
    });
    await check('inline and block formulas render while code and prices stay literal',async()=>{
      await render('行内 $E=mc^2$，以及 \\(a^2+b^2=c^2\\)。\n\n$$\n\\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}\n$$\n\n\\[\\int_0^1 x^2\\,dx=\\frac13\\]\n\n```python\nformula = "$x^2$"\n```\n\n售价 $20，另一个 $30。');
      assert.equal(await page.locator('.katex').count(),4);
      assert.equal(await page.locator('.katex-display').count(),2);
      assert.equal(await page.locator('.chat-code .katex').count(),0);
      assert.match(await page.locator('.chat-code code').innerText(),/\$x\^2\$/);
      assert.equal(await page.locator('.katex-error').count(),0);
      await page.evaluate(()=>document.fonts.ready);
      await page.screenshot({path:'/tmp/tinydrive-rich-chat-desktop.png',fullPage:true});
    });
    await check('model HTML, unsafe links and formula commands cannot create active content',async()=>{
      await render('<script>window.chatInjected=1</script>\n\n<img src=x onerror="window.chatInjected=1">\n\n[危险](javascript:alert(1)) [正常](https://example.org)\n\n$\\href{javascript:alert(1)}{click}$\n\n```html\n<img src=x onerror=alert(1)>\n```');
      assert.equal(await page.evaluate(()=>window.chatInjected),undefined);
      assert.equal(await page.locator('#answer script, #answer img, #answer iframe, #answer [onerror], #answer a[href^="javascript:"]').count(),0);
      assert.equal(await page.locator('#answer a[href="https://example.org"]').getAttribute('rel'),'noopener noreferrer');
      assert.match(await page.locator('.chat-code code').innerText(),/<img/);
    });
    await check('a large network chunk is revealed over many frames and completion drains the buffer',async()=>{
      await render('等待');
      const metrics=await page.evaluate(async()=>{
        const text='连续输出的中文和 emoji 🌟，没有整段跳出来。'.repeat(3);
        const samples=[];
        const stream=TinyChat.createStream(document.getElementById('answer'),{afterRender:()=>samples.push(document.getElementById('answer').textContent.length)});
        stream.push(text);
        await new Promise(resolve=>setTimeout(resolve,600));
        const early=document.getElementById('answer').textContent;
        await stream.finish(text+'\n\n**结束**');
        return {samples,total:text.length,early,final:document.getElementById('answer').textContent};
      });
      assert.ok(metrics.early.length>0 && metrics.early.length<metrics.total);
      assert.ok(metrics.early.length<=30,`typing was too fast: ${metrics.early.length} characters in 600 ms`);
      assert.ok(metrics.samples.length>=5,JSON.stringify(metrics.samples));
      assert.ok(!metrics.early.endsWith('\ud83c'));
      assert.match(metrics.final,/结束/);
      assert.equal(await page.locator('#answer strong').innerText(),'结束');
    });
    await check('a very large completed answer keeps a readable pace instead of flushing at completion',async()=>{
      await render('');
      const result=await page.evaluate(async()=>{
        const message=document.getElementById('answer');
        const stream=TinyChat.createStream(message);
        let completed=false;
        const ending=stream.finish('长回答也应逐字显示。'.repeat(1000)).then(()=>{completed=true;});
        await new Promise(resolve=>setTimeout(resolve,600));
        const count=message.querySelector('.chat-markdown')?.chatSource?.length || 0;
        const wasCompleted=completed;
        stream.stop();await ending;
        return {count,wasCompleted};
      });
      assert.ok(result.count>5 && result.count<=35,`large backlog revealed ${result.count} characters in 600 ms`);
      assert.equal(result.wasCompleted,false);
    });
    await check('partial fences become code immediately and growing code keeps its toolbar and scroll',async()=>{
      await render('说明\n\n```python\nprint("'+('x'.repeat(180))+'")\n');
      await page.evaluate(()=>{window.savedToolbar=document.querySelector('.chat-code-toolbar');document.querySelector('.chat-code pre').scrollLeft=120;});
      assert.equal(await page.locator('.chat-code pre').evaluate(element=>element.scrollLeft),120);
      await page.evaluate(()=>TinyChat.render(document.getElementById('answer'),'说明\n\n```python\nprint("'+('x'.repeat(180))+'")\nprint(2)\n```'));
      assert.equal(await page.evaluate(()=>window.savedToolbar===document.querySelector('.chat-code-toolbar')),true);
      assert.equal(await page.locator('.chat-code pre').evaluate(element=>element.scrollLeft),120);
      assert.match(await page.locator('.chat-code code').innerText(),/print\(2\)/);
    });
    await check('cancel stops queued characters, and a hidden conversation completes without animation delay',async()=>{
      await render('');
      const result=await page.evaluate(async()=>{
        const message=document.getElementById('answer');
        const stream=TinyChat.createStream(message);stream.push('取消后不继续吐字'.repeat(100));
        await new Promise(resolve=>setTimeout(resolve,60));stream.stop();
        const stopped=message.textContent;await new Promise(resolve=>setTimeout(resolve,150));
        const same=stopped===message.textContent;
        let visible=true;
        const background=TinyChat.createStream(message,{visible:()=>visible});
        background.push('后台完整答复');visible=false;
        await background.finish('后台完整答复');
        return {same,final:message.textContent};
      });
      assert.equal(result.same,true);assert.equal(result.final.trim(),'后台完整答复');
    });
    await check('code inside lists and quotations renders without breaking the answer',async()=>{
      await render('- 第一步\n\n  ```python\n  print(1)\n  ```\n\n> ```bash\n> python tree.py\n> ```');
      assert.equal(await page.locator('.chat-code').count(),2);
      assert.equal(await page.locator('li .chat-code code').innerText(),'print(1)');
      assert.equal(await page.locator('blockquote .chat-code code').innerText(),'python tree.py');
    });
    await check('reduced motion reveals text immediately',async()=>{
      await page.emulateMedia({reducedMotion:'reduce'});await render('');
      assert.equal(await page.evaluate(()=>{TinyChat.createStream(document.getElementById('answer')).push('无需动画');return document.getElementById('answer').textContent.trim();}),'无需动画');
      await page.emulateMedia({reducedMotion:'no-preference'});
    });
    await check('phone layout keeps code, long links, tables and formulas inside the message',async()=>{
      await page.setViewportSize({width:390,height:844});
      await render('### 圣诞树\n**运行方式**\n\n```python\n'+code+'\n# '+('long-code-'.repeat(30))+'\n```\n\n公式：$E=mc^2$\n\n| 名称 | 说明 |\n| --- | --- |\n| 星光 | '+('很长的表格内容'.repeat(15))+' |\n\n[长链接](https://example.org/'+('long'.repeat(50))+')');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
      const box=await page.locator('#answer').boundingBox();assert.ok(box.x+box.width<=390);
      await page.screenshot({path:'/tmp/tinydrive-rich-chat-mobile.png',fullPage:true});
    });
    assert.deepEqual(errors,[]);assert.deepEqual(failed,[]);
    console.log(`Passed ${passed} rich message/stream scenarios; all assets local, no page errors.`);
  } finally {await browser.close();await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);server.close();process.exitCode=1;});
