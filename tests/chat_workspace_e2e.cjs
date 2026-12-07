// Real workspace APIs; model jobs are controlled here to reproduce slow/late replies.
const assert = require('node:assert/strict');
const {randomBytes} = require('node:crypto');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = process.env.TINYDRIVE_URL || 'http://127.0.0.1:9000';
let passed = 0;
async function check(label, work) { await work(); console.log(`ok ${++passed} - ${label}`); }
(async () => {
  const browser = await chromium.launch({headless:true,
    ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}),args:['--no-sandbox']});
  const page = await browser.newPage();
  if (process.env.TINYDRIVE_WEB_ROOT) {
    const fs = require('node:fs');
    const path = require('node:path');
    await page.route(base+'/**',async route=>{
      const name=new URL(route.request().url()).pathname;
      if (name.startsWith('/api/')) return route.continue();
      const file=path.join(process.env.TINYDRIVE_WEB_ROOT,name==='/'?'index.html':name);
      if (!fs.existsSync(file) || !fs.statSync(file).isFile()) return route.continue();
      const type=file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':file.endsWith('.html')?'text/html':file.endsWith('.woff2')?'font/woff2':'application/octet-stream';
      await route.fulfill({path:file,contentType:type});
    });
  }
  page.setDefaultTimeout(15000);
  page.on('dialog', dialog => dialog.accept());
  const errors = [];
  page.on('pageerror',error => errors.push(error.message));
  let token;
  const request = async (method,url,data,expected=200) => {
    for (let attempt=0;attempt<20;attempt++) {
      const response = await page.request.fetch(base+url,{method,data,headers:{Authorization:`Bearer ${token}`}});
      if (response.status() === 429) {await page.waitForTimeout(150);continue;}
      assert.equal(response.status(),expected,`${method} ${url}: ${await response.text()}`);
      return response.json();
    }
    throw new Error('request remained rate limited');
  };
  const ready = () => page.waitForFunction(() => !driveState.loading && !assistantOperation);
  const choose = async title => {await page.locator('#sessList .sess').filter({has:page.getByText(title,{exact:true})}).click();await ready();};
  const ask = async question => {await page.locator('#assistantQuestion').fill(question);await page.locator('#assistantSend').click();};
  try {
    const credentials={username:`fixui_${Date.now().toString(36)}`,password:'workspace-fixes-test-pass'};
    await request('POST','/api/register',credentials,201);
    token=(await request('POST','/api/login',credentials)).token;
    await request('POST',`/api/ai/chat/${'0'.repeat(32)}/cancel`,{},404);
    assert.equal((await page.request.post(`${base}/api/ai/chat/${'0'.repeat(32)}/cancel`,{data:{}})).status(),401);
    await page.goto(base);
    await page.evaluate(token=>localStorage.setItem('tinydrive_token',token),token);
    await page.reload();await page.waitForSelector('.signed-in');await ready();
    const file = await request('POST','/api/files?name=move-me.txt',Buffer.from('real file content'),201);
    const share = await request('POST','/api/shares',{node_id:`f${file.id}`,perm:'read',expire_days:7},201);
    await check('share refresh fetches a cancellation made outside the page and shows feedback',async()=>{
      await page.locator('[data-nav=shares]').click();await page.waitForFunction(()=>document.getElementById('shareStatus').textContent.includes('已更新'));
      await request('DELETE',`/api/shares/${share.token}`);
      const fetched=page.waitForResponse(response=>response.url()===base+'/api/shares');
      await page.locator('#toSharesList').click();await fetched;
      await page.waitForFunction(()=>document.querySelector('#shareRows').textContent.includes('已取消'));
      assert.match(await page.locator('#shareStatus').innerText(),/已更新/);
    });
    await check('share refresh errors are visible and the refresh button remains usable',async()=>{
      await page.route(base+'/api/shares',route=>route.fulfill({status:500,contentType:'application/json',body:'{"error":"测试刷新失败"}'}));
      await page.locator('#toSharesList').click();await page.waitForFunction(()=>document.getElementById('shareStatus').textContent.includes('测试刷新失败'));
      assert.equal(await page.locator('#toSharesList').isEnabled(),true);
      await page.unroute(base+'/api/shares');await page.locator('#toSharesList').click();
      await page.waitForFunction(()=>document.getElementById('shareStatus').textContent.includes('已更新'));
    });
    await check('move dialog creates nested destination folders and moves the file into them',async()=>{
      await page.locator('#globalBack').click();await page.evaluate(()=>loadWorkspace());await ready();
      const row=page.locator(`#fileRows [data-id=f${file.id}]`);
      await row.locator('[data-act=more]').click();await page.locator('#ctxMenu [data-c=move]').click();
      await page.locator('#mvFolderName').fill('新建目标');await page.locator('#mvCreateFolder').click();
      await page.waitForFunction(()=>document.getElementById('mvFolderStatus').textContent.includes('已创建'));
      const parent=await page.locator('#mvSel').inputValue();assert.match(parent,/^d\d+$/);
      await page.locator('#mvFolderName').fill('内部目录');await page.locator('#mvCreateFolder').click();
      await page.waitForFunction(()=>document.getElementById('mvFolderStatus').textContent.includes('已创建「内部目录」'));
      const child=await page.locator('#mvSel').inputValue();assert.notEqual(child,parent);
      await page.locator('#modalOk').click();await page.waitForFunction(()=>!document.getElementById('modal').classList.contains('on'));
      const items=(await request('GET',`/api/items?parent=${child.slice(1)}`)).items;
      assert.ok(items.some(item=>item.id===`f${file.id}`));
    });
    const a=await request('POST','/api/ai/conversations',{});
    const b=await request('POST','/api/ai/conversations',{});
    await request('POST',`/api/ai/conversations/${a.id}/turns`,{question:'会话 A',answer:'A 的历史',kind:'help'});
    await request('POST',`/api/ai/conversations/${b.id}/turns`,{question:'会话 B',answer:'B 的历史',kind:'help'});
    await page.evaluate(()=>loadAssistantConversations());await ready();
    await page.locator('#aiEntry').click();
    await page.evaluate(()=>{assistant.model.replaceChildren(new Option('fixture','fixture'));updateAssistantControls();});
    const jobs=new Map();const cancellations=[];
    await page.route(base+'/api/ai/chat',async route=>{
      const payload=route.request().postDataJSON();const id=randomBytes(16).toString('hex');
      jobs.set(id,{payload,status:'pending',stage:'generating',elapsed_seconds:12,activity:{elapsed_seconds:12,events:[
        {kind:'stage',title:'正在整理答复',elapsed_seconds:0},
        {kind:'plan',title:'制定计划',goal:'核实游戏出品方与玩法',summary:'先查询官网，再核对玩法资料',elapsed_seconds:1,
          steps:[{title:'查询官方资料',status:'active'},{title:'结合证据回答',status:'pending'}]},
        {kind:'tool',title:'搜索网页',tool:'search_web',status:'succeeded',arguments:{query:'星布谷地 出品方'},
          elapsed_seconds:4,duration_ms:1200,sources:[{title:'游戏官方资料',url:'https://example.org/game'},
          {title:'不安全链接',url:'javascript:alert(1)'},{title:'含凭据链接',url:'https://user:secret@example.org/'}]},
      ]}});
      await route.fulfill({status:202,contentType:'application/json',body:JSON.stringify({task_id:id})});
    });
    await page.route(/\/api\/ai\/chat\/[a-f0-9]{32}(?:\/cancel)?$/,async route=>{
      const id=route.request().url().split('/').filter(Boolean).at(route.request().url().endsWith('/cancel')?-2:-1);
      const job=jobs.get(id);assert.ok(job);
      if(route.request().method()==='POST') {job.status='canceled';cancellations.push(id);}
      if(job.status==='pending') job.activity.elapsed_seconds=++job.elapsed_seconds;
      await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(job)});
    });
    const complete = async (job,answer) => {
      const conversation=await request('POST',`/api/ai/conversations/${job.payload.conversation_id}/turns`,{
        question:job.payload.message,answer,kind:'help'});
      Object.assign(job,{status:'succeeded',conversation,answer});
    };
    await check('a slow reply permits switching, new conversation creation and deletion',async()=>{
      await choose('会话 A');await ask('A 慢请求');await page.waitForFunction(()=>assistantRun?.relayId);
      assert.equal(await page.locator('#assistantNew').isEnabled(),true);
      assert.equal(await page.locator('#assistantDelete').isEnabled(),true);
      await choose('会话 B');assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/A 慢请求/);
      assert.equal(await page.locator('#assistantSend').isEnabled(),true);
      await page.locator('#assistantQuestion').fill('尚未发送的草稿');
      await choose('会话 A');await choose('会话 B');
      assert.equal(await page.locator('#assistantQuestion').inputValue(),'尚未发送的草稿');
      await page.locator('#assistantNew').click();await ready();
      assert.equal(await page.locator('#sessList .sess').count(),3);
      await page.locator('#assistantDelete').click();await ready();
      assert.equal(await page.locator('#sessList .sess').count(),2);
      assert.equal(await page.evaluate(()=>conversationRuns.size),1);
    });
    await check('processing details show actual queries, durations and safe sources and stay collapsed across polls',async()=>{
      await choose('会话 A');
      const details=page.locator('#assistantChat .assistant-activity').last();
      await details.getByText('星布谷地 出品方',{exact:false}).waitFor();
      assert.equal(await details.evaluate(element=>element.open),true);
      assert.match(await details.innerText(),/1\.2 秒/);
      assert.equal(await details.getByRole('link').count(),1);
      assert.equal(await details.getByRole('link').getAttribute('href'),'https://example.org/game');
      await details.locator('summary').click();
      const before=await details.locator('summary').innerText();
      await page.waitForFunction(before=>document.querySelector('#assistantChat .assistant-activity summary').textContent!==before,before);
      assert.equal(await details.evaluate(element=>element.open),false);
      await choose('会话 B');await choose('会话 A');
      assert.equal(await details.evaluate(element=>element.open),false);
    });
    await check('plans and evidence gaps update visibly without exposing executable markup',async()=>{
      const details=page.locator('#assistantChat .assistant-activity').last();
      await details.locator('summary').click();
      assert.match(await details.innerText(),/核实游戏出品方与玩法/);
      assert.match(await details.locator('.activity-steps').innerText(),/进行中.*查询官方资料/s);
      const id=await page.evaluate(()=>assistantRun.relayId);
      jobs.get(id).activity.events.push(
        {kind:'observation',title:'检查查询结果',summary:'官网仅有简介，尚未取得完整正文'},
        {kind:'plan',title:'调整计划',goal:'核实游戏出品方与玩法',summary:'改查官方公告 <script>alert(1)</script>',
          steps:[{title:'读取官网正文',status:'blocked'},{title:'查找官方公告',status:'active'}]});
      await details.getByText('改查官方公告 <script>alert(1)</script>',{exact:true}).waitFor();
      assert.match(await details.innerText(),/尚未取得完整正文/);
      assert.match(await details.locator('.activity-steps').last().innerText(),/待核实.*读取官网正文.*进行中.*查找官方公告/s);
      assert.equal(await details.locator('script').count(),0);
      await details.locator('summary').click();
    });
    await check('two conversations can reply concurrently and completion never changes the viewed conversation',async()=>{
      await choose('会话 B');await ask('B 慢请求');await page.waitForFunction(()=>assistantRun?.relayId);
      assert.equal(await page.evaluate(()=>conversationRuns.size),2);
      const jobA=[...jobs.values()].find(job=>String(job.payload.conversation_id)===String(a.id));
      await complete(jobA,'A 的独立回复');await page.waitForFunction(()=>conversationRuns.size===1);
      assert.match(await page.locator('#assistantTitle').innerText(),/会话 B/);
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/A 的独立回复/);
      await choose('会话 A');assert.match(await page.locator('#assistantChat').innerText(),/A 的独立回复/);
      await choose('会话 B');assert.match(await page.locator('#assistantChat').innerText(),/B 慢请求/);
      assert.equal(await page.locator('#assistantCancel').isVisible(),true);
    });
    await check('stop targets the current conversation and immediately restores its controls',async()=>{
      const id=await page.evaluate(()=>assistantRun.relayId);
      const canceled=page.waitForResponse(response=>response.url().endsWith(`/${id}/cancel`));
      await page.locator('#assistantCancel').click();
      await page.waitForFunction(()=>assistantRun===null);
      await canceled;
      assert.ok(cancellations.includes(id));assert.equal(await page.locator('#assistantSend').isEnabled(),true);
      assert.match(await page.locator('#assistantChat').innerText(),/已停止/);
      assert.match(await page.locator('#assistantChat .assistant-activity summary').last().innerText(),/已停止/);
      await choose('会话 A');await choose('会话 B');assert.match(await page.locator('#assistantChat').innerText(),/已停止/);
    });
    await check('deleting a running conversation cancels its job and cannot resurrect it',async()=>{
      await choose('会话 A');await ask('将被删除的请求');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      await page.locator('#assistantDelete').click();await ready();
      await page.waitForFunction(()=>conversationRuns.size===0);
      assert.ok(cancellations.includes(id));
      assert.equal(await page.locator('#sessList .sess').count(),1);
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/将被删除的请求/);
    });
    await check('clearing a running conversation cancels it and removes old and pending messages',async()=>{
      await choose('会话 B');await ask('清空时的请求');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      const canceled=page.waitForResponse(response=>response.url().endsWith(`/${id}/cancel`));
      await page.locator('#openDrawerBtn2').click();await page.locator('#clearChatBtn').click();await ready();
      await canceled;assert.ok(cancellations.includes(id));
      assert.equal(await page.evaluate(()=>conversationRuns.size),0);
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/清空时的请求|B 的历史/);
      await page.locator('#drawerClose').click();
    });
    await check('a background error is retained and remains visible when returning to its conversation',async()=>{
      await ask('后台失败的请求');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      await page.locator('#assistantNew').click();await ready();
      jobs.get(id).status='failed';jobs.get(id).error='模拟后台处理失败';
      await page.waitForFunction(()=>conversationRuns.size===0);
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/模拟后台处理失败/);
      await choose('会话 B');assert.match(await page.locator('#assistantChat').innerText(),/模拟后台处理失败/);
      assert.equal(await page.locator('#assistantSend').isEnabled(),true);
      const details=page.locator('#assistantChat .assistant-activity').last();
      assert.match(await details.locator('summary').innerText(),/未完成/);
      await details.locator('summary').click();
      assert.match(await details.innerText(),/游戏官方资料/);
    });
    await check('saved activity renders collapsed with its answer after a conversation is loaded',async()=>{
      const saved=await request('GET',`/api/ai/conversations/${b.id}`);
      const activity=[...jobs.values()][0].activity;
      saved.turns=[{user:'已保存的问题',assistant:'**已保存的答复**\n\n```python\nprint(1)\n```\n\n公式：$E=mc^2$',kind:'web',activity}];
      await page.route(base+`/api/ai/conversations/${b.id}`,route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(saved)}));
      await page.reload();await page.waitForSelector('.signed-in');await ready();
      if(await page.locator('#aiEntry').isVisible()) await page.locator('#aiEntry').click();
      await choose('会话 B');
      const details=page.locator('#assistantChat .assistant-activity').last();
      assert.equal(await details.evaluate(element=>element.open),false);
      assert.match(await page.locator('#assistantChat').innerText(),/已保存的答复/);
      assert.equal(await page.locator('#assistantChat .chat-markdown strong').last().innerText(),'已保存的答复');
      assert.equal(await page.locator('#assistantChat .chat-code code').last().innerText(),'print(1)');
      assert.equal(await page.locator('#assistantChat .katex').count(),1);
      await details.locator('summary').click();assert.match(await details.innerText(),/星布谷地 出品方/);
    });
    await check('completed processing details collapse automatically and can be reopened beside the answer',async()=>{
      await page.evaluate(()=>{assistant.model.replaceChildren(new Option('fixture','fixture'));updateAssistantControls();});
      await ask('自动收起检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      const details=page.locator('#assistantChat .assistant-activity').last();
      await details.getByText('星布谷地 出品方',{exact:false}).waitFor();
      assert.equal(await details.evaluate(element=>element.open),true);
      await complete(jobs.get(id),'处理完成后的答复');await page.waitForFunction(()=>conversationRuns.size===0);
      assert.equal(await details.evaluate(element=>element.open),false);
      assert.match(await page.locator('#assistantChat').innerText(),/处理完成后的答复/);
      await details.locator('summary').click();assert.match(await details.innerText(),/游戏官方资料/);
    });
    await check('streamed code appears while pending and survives switching without executing markup',async()=>{
      const previousTitle=await page.evaluate(()=>activeConversation.title);
      await ask('流式代码检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      const job=jobs.get(id);
      job.draft='```python\nprint("<script>window.streamInjected = true</script>")\n';
      job.stage='generating';job.timeout_seconds=250;
      await page.waitForFunction(()=>document.getElementById('assistantChat').textContent.includes('window.streamInjected'));
      assert.equal(await page.evaluate(()=>window.streamInjected),undefined);
      await page.locator('#assistantNew').click();await ready();
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/window.streamInjected/);
      await choose(previousTitle);
      assert.match(await page.locator('#assistantChat').innerText(),/window.streamInjected/);
      await complete(job,'完整代码答复');await page.waitForFunction(()=>conversationRuns.size===0);
      assert.match(await page.locator('#assistantChat').innerText(),/完整代码答复/);
    });
    await check('streamed output follows the bottom and respects scrolling up to read',async()=>{
      await ask('滚动跟随检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const job=jobs.get(await page.evaluate(()=>assistantRun.relayId));
      job.draft=Array.from({length:150},(_,i)=>`代码行 ${i}`).join('\n');
      await page.waitForFunction(()=>document.getElementById('assistantChat').textContent.includes('代码行 149'),null,{timeout:45000});
      assert.ok(await page.evaluate(()=>{const c=assistant.chat;return c.scrollHeight-c.scrollTop-c.clientHeight<64;}));
      await page.evaluate(()=>assistant.chat.scrollTop=0);
      job.draft+='\n末尾新增内容';
      await page.waitForFunction(()=>document.getElementById('assistantChat').textContent.includes('末尾新增内容'));
      assert.equal(await page.evaluate(()=>assistant.chat.scrollTop),0);
      await complete(job,'滚动检查完成');await page.waitForFunction(()=>conversationRuns.size===0);
    });
    await check('stalled and resumed output has a status and failures preserve partial code',async()=>{
      await ask('输出恢复检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const job=jobs.get(await page.evaluate(()=>assistantRun.relayId));
      job.draft='```python\nnp.arange(';job.output_chars=job.draft.length;job.output_idle_seconds=16;
      const status=page.locator('#assistantChat .assistant-stream-status').last();
      await status.getByText(/等待后续内容/).waitFor();
      job.stage='resuming';await status.getByText(/从断点继续/).waitFor();
      job.status='failed';job.error='模拟续接连接断开';
      await page.waitForFunction(()=>conversationRuns.size===0);
      assert.match(await page.locator('#assistantChat').innerText(),/np.arange\(/);
      assert.match(await status.innerText(),/答复未完成.*模拟续接连接断开/);
      assert.equal(await page.locator('#assistantSend').isEnabled(),true);
    });
    await check('a silent reasoning interval remains pending and reports the actual wait',async()=>{
      await ask('推理静默等待检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const job=jobs.get(await page.evaluate(()=>assistantRun.relayId));
      job.stage='reasoning';job.model_idle_seconds=40;
      await page.waitForFunction(()=>document.getElementById('assistantChat').textContent.includes('距上次数据 40 秒'));
      assert.equal(await page.locator('#assistantCancel').isEnabled(),true);
      job.model_idle_seconds=0;
      await page.waitForFunction(()=>document.getElementById('assistantChat').textContent.includes('模型正在分析问题'));
      await complete(job,'静默后正常返回');await page.waitForFunction(()=>conversationRuns.size===0);
      assert.match(await page.locator('#assistantChat').innerText(),/静默后正常返回/);
    });
    await check('cancel during smooth code output keeps all received code and rejects queued updates',async()=>{
      await ask('停止逐字输出检查');await page.waitForFunction(()=>assistantRun?.relayId);
      const id=await page.evaluate(()=>assistantRun.relayId);
      const job=jobs.get(id);
      job.draft='```python\n'+Array.from({length:80},(_,i)=>`print(${i})`).join('\n');
      await page.waitForFunction(()=>assistantRun?.draft?.includes('print(79)') && assistantRun.message.querySelector('.chat-code'));
      const canceled=page.waitForResponse(response=>response.url().endsWith(`/${id}/cancel`));
      await page.locator('#assistantCancel').click();await canceled;
      await page.waitForFunction(()=>conversationRuns.size===0);
      assert.match(await page.locator('#assistantChat .chat-code code').last().innerText(),/print\(79\)/);
      assert.match(await page.locator('#assistantChat .assistant-stream-status').last().innerText(),/已停止回复/);
      job.draft+='\nlate_update_should_never_appear';
      await page.waitForTimeout(400);
      assert.doesNotMatch(await page.locator('#assistantChat').innerText(),/late_update_should_never_appear/);
      assert.equal(await page.locator('#assistantSend').isEnabled(),true);
    });
    assert.deepEqual(errors,[]);
    console.log(`Passed ${passed} workspace/chat scenarios; no uncaught page errors.`);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
