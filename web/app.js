// TinyDrive 前端（原生 JS + fetch）
const msg = document.getElementById("msg");
const TOKEN_KEY = "tinydrive_token";
const assistant = {
  conversation: document.getElementById("assistantConversation"),
  newConversation: document.getElementById("assistantNew"),
  deleteConversation: document.getElementById("assistantDelete"),
  compact: document.getElementById("assistantCompact"),
  usage: document.getElementById("assistantUsage"),
  conversationStatus: document.getElementById("assistantConversationStatus"),
  file: document.getElementById("assistantFile"),
  notice: document.getElementById("assistantNotice"),
  webSearch: document.getElementById("assistantWebSearch"),
  model: document.getElementById("assistantModel"),
  modelFetch: document.getElementById("assistantModelFetch"),
  modelStatus: document.getElementById("assistantModelStatus"),
  unlock: document.getElementById("assistantUnlock"),
  accessDialog: document.getElementById("assistantAccessDialog"),
  accessCode: document.getElementById("assistantAccessCode"),
  accessSubmit: document.getElementById("assistantAccessSubmit"),
  accessStatus: document.getElementById("assistantAccessStatus"),
  chat: document.getElementById("assistantChat"),
  prompts: document.getElementById("assistantPrompts"),
  question: document.getElementById("assistantQuestion"),
  send: document.getElementById("assistantSend"),
  cancel: document.getElementById("assistantCancel"),
};
let currentUserId = null;
let uploading = false;
let assistantRun = null;
let activeConversation = null;
let assistantConversations = [];
let assistantModelAccess = null;
const approvedFileQuestions = new Set();
const CONVERSATIONS_API = "/api/ai/conversations";
const ASSISTANT_ACCESS_API = "/api/ai/access";

function show(text, ok) {
  msg.textContent = text;
  msg.className = "msg " + (ok ? "ok" : "error");
}

function setSignedIn(signedIn) {
  document.getElementById("workspace").classList.toggle("signed-in", signedIn);
  document.getElementById("auth").hidden = signedIn;
  document.getElementById("panel").hidden = !signedIn;
}

async function api(path, opts = {}, token = localStorage.getItem(TOKEN_KEY)) {
  opts.headers = opts.headers || {};
  if (token) opts.headers["Authorization"] = "Bearer " + token;
  if (opts.json) {
    opts.method = opts.method || "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  const resp = await fetch(path, opts);
  return { status: resp.status, data: await resp.json().catch(() => ({})) };
}

async function login() {
  const username = usernameEl().value, password = passwordEl().value;
  const { status, data } = await api("/api/login", { json: { username, password } });
  if (status === 200) {
    localStorage.setItem(TOKEN_KEY, data.token);
    enterPanel();
  } else {
    show(data.error || "登录失败", false);
  }
}

async function register_() {
  const username = usernameEl().value, password = passwordEl().value;
  const { status, data } = await api("/api/register", { json: { username, password } });
  show(status === 201 ? "注册成功，请登录" : (data.error || "注册失败"), status === 201);
}

async function logout() {
  await api("/api/logout", { method: "POST" });
  localStorage.removeItem(TOKEN_KEY);
  currentUserId = null;
  setSignedIn(false);
  resetAssistant();
  document.getElementById("shareResult").hidden = true;
  const link = document.getElementById("shareUrl");
  link.removeAttribute("href");
  link.textContent = "";
  show("已退出", true);
}

async function enterPanel() {
  const token = localStorage.getItem(TOKEN_KEY);
  const { status, data } = await api("/api/me", {}, token);
  if (token !== localStorage.getItem(TOKEN_KEY)) return;
  if (status !== 200) {
    currentUserId = null;
    localStorage.removeItem(TOKEN_KEY);
    return;
  }
  currentUserId = data.id;
  document.getElementById("who").textContent = data.username;
  resetAssistant();
  setSignedIn(true);
  show("");
  loadAssistantConversations();
  refreshAssistantAccess(token);
  refreshFiles();
}

async function refreshFiles() {
  const token = localStorage.getItem(TOKEN_KEY);
  const { status, data } = await api("/api/files", {}, token);
  if (status !== 200 || token !== localStorage.getItem(TOKEN_KEY)) return;
  setAssistantFiles(data.files);
  const tbody = document.getElementById("fileList");
  tbody.innerHTML = "";
  document.getElementById("emptyTip").hidden = data.files.length > 0;
  for (const f of data.files) {
    const tr = document.createElement("tr");
    tr.className = "file-row";
    tr.innerHTML =
      `<td><div class="file-name">${escapeHtml(f.filename)}</div><div class="tags" id="tags-${f.id}"></div></td>` +
      `<td class="file-size">${formatSize(f.size_bytes)}</td>` +
      `<td><div class="file-actions"></div></td>`;
    const ops = tr.lastElementChild.firstElementChild;
    const dl = document.createElement("button");
    dl.className = "small";
    dl.textContent = "下载";
    dl.onclick = () => download(f.id, f.filename);
    const ai = document.createElement("button");
    ai.className = "small";
    ai.textContent = "问 AI";
    ai.onclick = () => focusAssistant(f.id);
    const share = document.createElement("button");
    share.className = "small";
    share.textContent = "分享";
    share.onclick = () => shareFile(f.id);
    const del = document.createElement("button");
    del.className = "small secondary";
    del.textContent = "删除";
    del.onclick = () => removeFile(f.id);
    ops.append(dl, ai, share, del);
    tbody.appendChild(tr);
    loadTags(f.id);
  }
}

// 加载已确认/待确认标签，显示在文件名下方
async function loadTags(fileId) {
  const token = localStorage.getItem(TOKEN_KEY);
  const { status, data } = await api(`/api/files/${fileId}/ai`, {}, token);
  if (status === 200 && token === localStorage.getItem(TOKEN_KEY)) {
    renderFileTags(fileId, data.tags);
  }
}

function renderFileTags(fileId, tags) {
  const box = document.getElementById("tags-" + fileId);
  if (!box) return;
  box.replaceChildren();
  for (const t of tags) {
    const span = document.createElement("span");
    span.className = "tag" + (t.confirmed ? "" : " pending");
    span.textContent = t.tag + (t.confirmed ? "" : "（待确认）");
    box.appendChild(span);
  }
}

const helpTopics = [
  [/网盘(?:怎么|怎样)用|(?:使用|操作)(?:这个)?网盘/, "登录后选个文件，点「上传」。传完就在列表里，想下载、分享、删除都从那儿点。也能把文件选给我分析。"],
  [/格式|文件类型|(?:能|支持|可以)[^？?]*(?:PDF|DOCX|XLSX)/i, "TXT、Markdown、HTML、PDF、DOCX、XLSX、JSON、CSV 和 LOG 都能分析，一个文件最多 50 MB。PDF 得有能提取的文字。"],
  [/^(?:怎么|如何)(?:进行|使用)?(?:AI\s*)?(?:分析|总结)/i, "先在上面选文件。要摘要、关键词或标签，点对应按钮就行。想问文件里某个细节，选好模型后直接问。"],
  [/续传|分片|上传中断/, "用原来的浏览器和账号，重新选中断前那个文件再点「上传」。超过 8 MiB 的文件会分片，只补没传上去的部分。"],
  [/分享|链接|有效期/, "点文件旁的「分享」，把链接复制给对方。有链接就能下载，默认 1 天有效。"],
  [/上传|怎么存|如何存/, "在文件列表上面选好文件，再点「上传」。传完就能在列表里看到。"],
  [/下载/, "点文件旁的「下载」就行，浏览器会按原文件名保存。"],
  [/删除/, "点文件旁的「删除」。这个文件的分享链接也会一起失效。"],
  [/登录|注册|账号|账户/, "有账号就输用户名和密码，点「登录」。第一次用，先点「注册」。"],
];

function updateAssistantControls() {
  const busy = assistantRun !== null;
  assistant.conversation.disabled = busy || assistantConversations.length === 0;
  assistant.newConversation.disabled = busy || assistantConversations.length >= 5;
  assistant.deleteConversation.disabled = busy || !activeConversation;
  assistant.compact.disabled = busy || (activeConversation?.turn_count || 0) < 2;
  assistant.file.disabled = busy || assistant.file.options.length < 2;
  assistant.model.disabled = busy || assistant.model.options.length < 2;
  assistant.modelFetch.disabled = busy;
  assistant.unlock.hidden = assistantModelAccess?.enabled === true;
  assistant.unlock.disabled = busy;
  assistant.accessSubmit.disabled = busy || assistantModelAccess?.can_activate === false;
  assistant.send.disabled = busy;
  assistant.webSearch.disabled = busy || Boolean(assistant.file.value);
  if (assistant.file.value) assistant.webSearch.checked = false;
  assistant.question.placeholder = assistant.file.value ? "问所选文件里的内容"
    : assistant.webSearch.checked ? "输入要搜索的问题" : "例如：怎么分享文件？";
  assistant.notice.textContent = assistant.file.value
    ? "文件问答会把相关片段发往中转站。摘要、关键词和标签快捷操作在本机完成。"
    : assistant.webSearch.checked
      ? "客服会结合当前问题和相关上文选择联网工具，并给出来源。"
      : "自由问答会发送至中转站。选择文件后可以根据文件内容提问。";
  for (const button of assistant.prompts.querySelectorAll("button")) {
    button.disabled = busy;
  }
  assistant.cancel.hidden = !assistantRun?.taskId;
  assistant.cancel.disabled = !!assistantRun?.canceling;
}

function setAssistantFiles(files) {
  const selected = assistant.file.value || String(activeConversation?.file_id || "");
  assistant.file.replaceChildren(new Option("选择文件进行问答", ""));
  for (const file of files) {
    assistant.file.add(new Option(file.filename, file.id));
  }
  assistant.file.value = files.some(file => String(file.id) === selected) ? selected : "";
  updateAssistantControls();
}

function focusAssistant(fileId) {
  if (fileId !== undefined && !assistantRun) {
    assistant.file.value = String(fileId);
    saveAssistantFileSelection();
  }
  const title = document.getElementById("assistantTitle");
  title.focus({ preventScroll: true });
  title.parentElement.scrollIntoView({ block: "nearest" });
}

function scrollAssistant() {
  assistant.chat.scrollTop = assistant.chat.scrollHeight;
}

function assistantMessage(text, isUser = false) {
  const message = document.createElement("div");
  message.className = "assistant-message" + (isUser ? " user" : "");
  message.textContent = text;
  assistant.chat.appendChild(message);
  scrollAssistant();
  return message;
}

function showAssistantSources(message, documentSource) {
  if (!documentSource) return;
  const sources = document.createElement("p");
  sources.className = "assistant-source";
  const lines = documentSource.sources.map(({id, line_start, line_end}) =>
    `[${id}] 第 ${line_start === line_end ? line_start : `${line_start}–${line_end}`} 行`);
  sources.textContent = `参考 · ${documentSource.filename}\n提取文本 ${lines.join("，")}`;
  message.append(sources);
  scrollAssistant();
}

function showWebSources(message, items) {
  if (!items?.length) return;
  const block = document.createElement("div");
  block.className = "assistant-source assistant-web-sources";
  const label = document.createElement("p");
  label.textContent = "网页来源";
  block.append(label);
  for (const item of items) {
    let url;
    try {
      url = new URL(item.url);
    } catch {
      continue;
    }
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) continue;
    const link = document.createElement("a");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = `[${item.id}] ${item.title}`;
    block.append(link);
  }
  message.append(block);
  scrollAssistant();
}

function resetAssistant() {
  assistantRun = null;
  activeConversation = null;
  assistantConversations = [];
  assistantModelAccess = null;
  approvedFileQuestions.clear();
  assistant.webSearch.checked = false;
  if (assistant.accessDialog.open) assistant.accessDialog.close();
  clearAssistantAccess();
  assistant.conversationStatus.textContent = "";
  assistant.model.replaceChildren(new Option("先获取模型", ""));
  assistant.modelStatus.textContent = "";
  assistant.question.value = "";
  setAssistantFiles([]);
  displayAssistantConversation(null);
}

function updateConversationPicker() {
  const id = String(activeConversation?.id || "");
  assistant.conversation.replaceChildren(new Option(
    assistantConversations.length ? "选择会话" : "暂无会话", ""
  ));
  assistant.conversation.options[0].disabled = true;
  for (const conversation of assistantConversations) {
    assistant.conversation.add(new Option(conversation.title, conversation.id));
  }
  assistant.conversation.value = id;
  const count = `${assistantConversations.length} / 5 个会话`;
  const bytes = activeConversation?.context_bytes;
  assistant.usage.textContent = bytes === undefined ? count : `${count} · ${(bytes / 1024).toFixed(1)} / 256 KiB`;
  updateAssistantControls();
}

function rememberConversation(conversation) {
  activeConversation = conversation;
  const index = assistantConversations.findIndex(item => item.id === conversation.id);
  if (index === -1) assistantConversations.unshift(conversation);
  else assistantConversations[index] = conversation;
  updateConversationPicker();
}

function displayAssistantConversation(conversation) {
  if (conversation) rememberConversation(conversation);
  else {
    activeConversation = null;
    updateConversationPicker();
  }
  const file = String(conversation?.file_id || "");
  assistant.file.value = [...assistant.file.options].some(option => option.value === file) ? file : "";
  if (conversation?.model && [...assistant.model.options].some(option => option.value === conversation.model)) {
    assistant.model.value = conversation.model;
  }
  assistant.chat.replaceChildren();
  assistantMessage("在。网盘怎么用可以直接问，想聊文件里的内容就先选个文件。");
  const summaries = Object.values(conversation?.file_summaries || {}).map(
    ({ filename, summary }) => [`${filename}的早期问答摘要`, summary]
  );
  for (const [label, content] of [["早期对话摘要", conversation?.summary], ["本地文件分析摘要", conversation?.local_summary], ...summaries]) {
    if (!content) continue;
    const details = document.createElement("details");
    details.className = "assistant-message summary";
    const heading = document.createElement("summary");
    heading.textContent = label;
    const body = document.createElement("p");
    body.textContent = content;
    details.append(heading, body);
    assistant.chat.append(details);
  }
  for (const turn of conversation?.turns || []) {
    assistantMessage(turn.user, true);
    const message = assistantMessage(turn.assistant);
    showAssistantSources(message, turn.document);
    showWebSources(message, turn.web_sources);
  }
  scrollAssistant();
}

function beginAssistantRun() {
  if (assistantRun) return null;
  assistantRun = { token: localStorage.getItem(TOKEN_KEY) };
  updateAssistantControls();
  return assistantRun;
}

async function withConversation(runAction) {
  const run = beginAssistantRun();
  if (!run) return;
  assistant.conversationStatus.textContent = "";
  try {
    await runAction(run);
  } catch (error) {
    if (isCurrentAssistantRun(run)) {
      assistant.conversation.value = String(activeConversation?.id || "");
      assistant.conversationStatus.textContent = error.message;
    }
  } finally {
    finishAssistantRun(run);
  }
}

async function openAssistantConversation(id, run) {
  const conversation = await assistantData(`${CONVERSATIONS_API}/${id}`, run.token);
  if (isCurrentAssistantRun(run)) displayAssistantConversation(conversation);
}

function loadAssistantConversations() {
  return withConversation(async run => {
    const data = await assistantData(CONVERSATIONS_API, run.token);
    if (!isCurrentAssistantRun(run)) return;
    assistantConversations = data.conversations;
    displayAssistantConversation(null);
    if (assistantConversations.length) await openAssistantConversation(assistantConversations[0].id, run);
  });
}

function chooseAssistantConversation(id) {
  if (id) return withConversation(run => openAssistantConversation(id, run));
}

async function createAssistantConversation(run) {
  const conversation = await assistantData(CONVERSATIONS_API, run.token, { json: {} });
  if (isCurrentAssistantRun(run)) displayAssistantConversation(conversation);
}

function newAssistantConversation() {
  return withConversation(createAssistantConversation);
}

function deleteAssistantConversation() {
  if (!activeConversation || !window.confirm("删除这个会话及其聊天记录？")) return;
  return withConversation(async run => {
    const id = activeConversation.id;
    await assistantData(`${CONVERSATIONS_API}/${id}`, run.token, { method: "DELETE" });
    if (!isCurrentAssistantRun(run)) return;
    assistantConversations = assistantConversations.filter(item => item.id !== id);
    displayAssistantConversation(null);
    if (assistantConversations.length) await openAssistantConversation(assistantConversations[0].id, run);
  });
}

function compactAssistantConversation() {
  if (!activeConversation || !window.confirm("较早的聊天记录将替换为摘要，最近的问答将保留。压缩后无法还原，是否继续？")) return;
  return withConversation(async run => {
    const { id, context_bytes: before } = activeConversation;
    const compacted = await assistantData(`${CONVERSATIONS_API}/${id}/compact`, run.token, { json: {} });
    if (!isCurrentAssistantRun(run)) return;
    displayAssistantConversation(compacted);
    assistant.conversationStatus.textContent = compacted.context_bytes < before
      ? "已压缩上下文。"
      : "目前没有可进一步压缩的内容。";
  });
}

async function storeAssistantFileSelection(fileId, run) {
  await assistantData(`${CONVERSATIONS_API}/${activeConversation.id}/selection`, run.token, { json: { file_id: fileId } });
  if (isCurrentAssistantRun(run)) activeConversation.file_id = fileId;
}

function saveAssistantFileSelection() {
  updateAssistantControls();
  if (!activeConversation) return;
  return withConversation(async run => {
    try {
      await storeAssistantFileSelection(Number(assistant.file.value) || null, run);
    } catch (error) {
      if (isCurrentAssistantRun(run)) assistant.file.value = String(activeConversation.file_id || "");
      throw error;
    }
  });
}

async function saveAssistantTurn(run, question, answer, kind) {
  const conversation = await assistantData(`${CONVERSATIONS_API}/${activeConversation.id}/turns`, run.token, {
    json: { question, answer, kind },
  });
  if (isCurrentAssistantRun(run)) rememberConversation(conversation);
}

function submitAssistantQuestion(event) {
  event.preventDefault();
  if (assistantRun) return;
  const question = assistant.question.value.trim();
  if (!question) return;
  assistant.question.value = "";
  askAssistant(question);
}

async function askAssistant(question) {
  if (assistantRun) return;
  const fileId = Number(assistant.file.value);
  const filename = assistant.file.selectedOptions[0]?.textContent;
  const model = assistant.model.value;
  const useWeb = !fileId && assistant.webSearch.checked;
  const helpRequest = /^(?:请问\s*)?(?:怎么|如何|怎样|哪里|可以|能否|能不能|支持|什么|上传中断|网盘(?:怎么|怎样)用)/.test(question)
    || /^(?:文件格式|文件类型|分享链接有效期|断点续传|分片上传|分享|上传|下载|删除|登录|注册)[？?]?$/.test(question);
  const help = !fileId && !useWeb && helpRequest ? helpTopics.find(([pattern]) => pattern.test(question)) : undefined;
  let kind;
  if (help) kind = "help";
  else if (/^(?:提取关键词|提取关键字)[。？！?]?$/.test(question)) kind = "keywords";
  else if (/^查看分类和标签[。？！?]?$/.test(question)) kind = "labels";
  else if (/^(?:总结文件|文件摘要)[。？！?]?$/.test(question)) kind = "summary";
  else if (/^分析文件[。？！?]?$/.test(question)) kind = "overview";
  if (kind && kind !== "help" && !fileId) {
    assistantMessage("请先选择要分析的文件，再提问。");
    assistant.file.focus();
    return;
  }
  if (!kind && !model) {
    const mode = fileId ? "文件问答" : useWeb ? "联网搜索" : "自由问答";
    assistantMessage(`${mode}需要先获取模型列表并选择一个模型。`);
    assistant.question.value = question;
    (assistant.model.disabled ? assistant.modelFetch : assistant.model).focus();
    return;
  }
  if (!kind && fileId && !approvedFileQuestions.has(fileId)) {
    const approved = window.confirm(
      `允许将「${filename}」的相关片段和该文件的问答发给中转站吗？较短的文件可能会发送全文。`
    );
    if (!approved) {
      assistant.question.value = question;
      return;
    }
    approvedFileQuestions.add(fileId);
  }
  const run = beginAssistantRun();
  assistant.conversationStatus.textContent = "";
  try {
    if (!activeConversation) {
      await createAssistantConversation(run);
      if (!isCurrentAssistantRun(run)) return;
      if (fileId) {
        assistant.file.value = String(fileId);
        await storeAssistantFileSelection(fileId, run);
        if (!isCurrentAssistantRun(run)) return;
      }
    }
    assistantMessage(question, true);
    if (kind === "help") {
      await saveAssistantTurn(run, question, help[1], "help");
      if (isCurrentAssistantRun(run)) assistantMessage(help[1]);
    } else if (kind) {
      run.fileId = fileId;
      run.filename = filename;
      await analyzeForAssistant(kind, run, question);
    } else {
      await replyFromModel(question, run, model, fileId, useWeb);
    }
  } catch (error) {
    if (isCurrentAssistantRun(run)) {
      if (run.message) run.message.textContent = error.message;
      else assistantMessage(error.message);
      if (!assistant.question.value) assistant.question.value = question;
    }
  } finally {
    finishAssistantRun(run);
  }
}

async function assistantData(path, token, opts = {}, expected = 200) {
  const { status, data } = await api(path, opts, token);
  if (status !== expected) {
    const message = status === 401 ? "登录已失效，请重新登录。" : data.error;
    throw Object.assign(new Error(message || "请求失败，请稍后重试。"), { status });
  }
  return data;
}

function isCurrentAssistantRun(run) {
  return assistantRun === run && run.token === localStorage.getItem(TOKEN_KEY);
}

function finishAssistantRun(run) {
  if (assistantRun !== run) return;
  assistantRun = null;
  updateAssistantControls();
  scrollAssistant();
}

async function relayJob(path, payload, run) {
  const { task_id: id } = await assistantData(path, run.token, { json: payload }, 202);
  const maxAttempts = payload.web_search ? 140 : 40;
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    if (!isCurrentAssistantRun(run)) return null;
    await new Promise(resolve => setTimeout(resolve, 1000));
    if (!isCurrentAssistantRun(run)) return null;
    const result = await assistantData(`/api/ai/chat/${id}`, run.token);
    if (!isCurrentAssistantRun(run)) return null;
    if (result.status === "failed") throw new Error(result.error);
    if (result.status === "succeeded") return result;
  }
  throw new Error("等待中转站回复超时，请稍后重试。");
}

function setAssistantAccess(state) {
  const previousError = assistantModelAccess?.activation_error;
  const wasEnabled = assistantModelAccess?.enabled;
  assistantModelAccess = state;
  if (!state.enabled) {
    assistant.model.replaceChildren(new Option("先开通问答", ""));
    assistant.modelStatus.textContent = "当前账号未开通大模型问答。";
  } else if (wasEnabled === false) {
    assistant.model.replaceChildren(new Option("先获取模型", ""));
    assistant.modelStatus.textContent = "";
  }
  if (assistant.accessDialog.open && !state.enabled) {
    if (state.can_activate === false || assistant.accessStatus.textContent === previousError) {
      assistant.accessStatus.textContent = state.activation_error || "";
    }
  }
  updateAssistantControls();
}

async function refreshAssistantAccess(token) {
  const previous = assistantModelAccess;
  try {
    const state = await assistantData(ASSISTANT_ACCESS_API, token);
    if (token === localStorage.getItem(TOKEN_KEY) && previous === assistantModelAccess) {
      setAssistantAccess(state);
    }
  } catch {
    // The model and activation endpoints also check access when used.
  }
}

function openAssistantAccess() {
  if (assistantRun || assistant.accessDialog.open) return;
  clearAssistantAccess();
  assistant.accessDialog.showModal();
  refreshAssistantAccess(localStorage.getItem(TOKEN_KEY));
}

function clearAssistantAccess() {
  assistant.accessCode.value = "";
  assistant.accessStatus.textContent = "";
}

async function submitAssistantAccess(event) {
  event.preventDefault();
  const run = beginAssistantRun();
  if (!run) return;
  const code = assistant.accessCode.value.trim();
  assistant.accessCode.value = "";
  assistant.accessStatus.textContent = "正在验证…";
  let granted = false;
  try {
    await assistantData(ASSISTANT_ACCESS_API, run.token, { json: { code } });
    if (!isCurrentAssistantRun(run)) return;
    setAssistantAccess({ enabled: true });
    assistant.accessDialog.close();
    granted = true;
  } catch (error) {
    if (!isCurrentAssistantRun(run)) return;
    assistant.accessStatus.textContent = error.message;
    assistant.accessCode.focus();
  } finally {
    finishAssistantRun(run);
  }
  if (granted) fetchAssistantModels();
}

async function fetchAssistantModels() {
  if (assistantModelAccess?.enabled === false) {
    openAssistantAccess();
    return;
  }
  const run = beginAssistantRun();
  if (!run) return;
  assistant.modelStatus.textContent = "正在获取模型…";
  let needsAccess = false;
  try {
    const result = await relayJob("/api/ai/models", {}, run);
    if (!result) return;
    setAssistantAccess({ enabled: true });
    const previous = assistant.model.value || activeConversation?.model;
    const { models } = result;
    assistant.model.replaceChildren(new Option(models.length ? "选择一个模型" : "暂无可用模型", ""));
    for (const model of models) assistant.model.add(new Option(model, model));
    if (models.includes(previous)) assistant.model.value = previous;
    assistant.modelStatus.textContent = models.length
      ? `已获取 ${models.length} 个模型`
      : "中转站没有返回可用模型。";
  } catch (error) {
    if (isCurrentAssistantRun(run)) {
      needsAccess = error.status === 403;
      if (needsAccess) setAssistantAccess({ enabled: false });
      assistant.modelStatus.textContent = error.message;
    }
  } finally {
    finishAssistantRun(run);
  }
  if (needsAccess) openAssistantAccess();
}

async function replyFromModel(question, run, model, fileId, useWeb) {
  run.message = assistantMessage(fileId ? "正在查找文件里的相关内容…"
    : useWeb ? "正在判断需要查什么，再整理答复…" : "正在等待大模型回复…");
  const payload = { conversation_id: activeConversation.id, model, message: question };
  if (fileId) payload.file_id = fileId;
  if (useWeb) payload.web_search = true;
  let result;
  try {
    result = await relayJob("/api/ai/chat", payload, run);
  } catch (error) {
    if (isCurrentAssistantRun(run) && error.status === 403) setAssistantAccess({ enabled: false });
    throw error;
  }
  if (!result) return;
  rememberConversation(result.conversation);
  run.message.textContent = result.answer;
  showAssistantSources(run.message, result.document);
  showWebSources(run.message, result.web_sources);
}

async function waitForAssistantTask(run) {
  const created = await assistantData("/api/ai/tasks", run.token, {
    json: { type: "summarize", file_ids: [run.fileId] },
  }, 201);
  if (!isCurrentAssistantRun(run)) return;
  const taskPath = `/api/ai/tasks/${created.task_id}`;
  if (!created.cached) {
    run.taskId = created.task_id;
    updateAssistantControls();
  }
  for (let attempt = 0; attempt < 30; attempt++) {
    if (attempt > 0 || !created.cached) await new Promise(resolve => setTimeout(resolve, 2000));
    if (!isCurrentAssistantRun(run)) return;
    const task = await assistantData(taskPath, run.token);
    if (!isCurrentAssistantRun(run)) return;
    if (task.status === "succeeded") return task.result?.results?.[0];
    if (task.status === "failed") throw new Error(task.error || "文件分析失败。");
    if (task.status === "canceled") throw new Error("已取消本次分析。");
    run.message.textContent = task.status === "queued"
      ? `「${run.filename}」正在排队…`
      : `「${run.filename}」正在分析（${task.progress || 0}%）…`;
    scrollAssistant();
  }
  throw new Error("分析还在进行，请稍后再查看。");
}

async function analyzeForAssistant(kind, run, question) {
  run.message = assistantMessage("正在读取分析结果…");
  const filePath = `/api/files/${run.fileId}/ai`;
  let details = await assistantData(filePath, run.token);
  if (!isCurrentAssistantRun(run)) return;
  let result = details.results[0];
  if (!result) {
    const taskResult = await waitForAssistantTask(run);
    if (!isCurrentAssistantRun(run)) return;
    details = await assistantData(filePath, run.token);
    if (!isCurrentAssistantRun(run)) return;
    result = details.results[0] || taskResult;
  }
  if (!result) throw new Error("这个文件暂无分析结果。");
  run.taskId = null;
  updateAssistantControls();
  renderFileTags(run.fileId, details.tags);
  const answer = renderAssistantAnalysis(run, kind, result, details.tags);
  try {
    await saveAssistantTurn(run, question, answer, "file");
  } catch (error) {
    if (isCurrentAssistantRun(run)) assistantMessage(`分析结果未存入会话。 ${error.message}`);
  }
}

async function cancelAssistantAnalysis() {
  const run = assistantRun;
  if (!run?.taskId || run.canceling) return;
  run.canceling = true;
  updateAssistantControls();
  try {
    const { status } = await api(`/api/ai/tasks/${run.taskId}/cancel`, { json: {} }, run.token);
    if (!isCurrentAssistantRun(run)) return;
    if (status === 200) {
      run.message.textContent = "已取消本次分析。";
      assistantRun = null;
    } else if (status !== 409) {
      assistantMessage("取消失败，请稍后重试。");
    }
  } catch {
    if (isCurrentAssistantRun(run)) assistantMessage("取消失败，请检查网络连接。");
  } finally {
    run.canceling = false;
    updateAssistantControls();
  }
}

function renderAssistantAnalysis(run, kind, result, tags) {
  const lines = [`「${run.filename}」`];
  if (kind === "summary" || kind === "overview") {
    lines.push("摘要：" + (result.summary || "可提取的文本不足，暂时没有摘要。"));
  }
  if (kind === "keywords" || kind === "overview") {
    lines.push("关键词：" + (result.keywords?.join("、") || "暂无关键词"));
  }
  const showLabels = kind === "labels" || kind === "overview";
  if (showLabels) {
    lines.push(`分类：${result.category || "暂无分类"}（置信度 ${Math.round(result.confidence * 100)}%）`);
  }
  run.message.textContent = lines.join("\n");
  if (!showLabels) return run.message.textContent;

  const suggestions = [...tags];
  const knownTags = new Set(tags.map(tag => tag.tag));
  // 同内容的缓存结果可能属于另一条文件记录，可从分析结果恢复建议。
  for (const tag of new Set([result.category, ...(result.keywords || [])])) {
    if (tag && !knownTags.has(tag)) suggestions.push({ tag, confirmed: false });
  }
  if (suggestions.length) renderAssistantTags(run, suggestions);
  if (suggestions.length) lines.push(`标签：${suggestions.map(tag => tag.tag).join("、")}`);
  return lines.join("\n");
}

function renderAssistantTags(run, tags) {
  const tagBox = document.createElement("div");
  tagBox.className = "assistant-tags";
  const checks = [];
  for (const t of tags) {
    const label = document.createElement("label");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = t.confirmed;
    cb.disabled = t.confirmed;
    cb.value = t.tag;
    checks.push(cb);
    label.append(cb, t.tag);
    tagBox.appendChild(label);
  }
  run.message.appendChild(tagBox);
  if (checks.every(check => check.disabled)) return;
  const confirm = document.createElement("button");
  confirm.className = "small";
  confirm.textContent = "确认所选标签";
  tagBox.appendChild(confirm);
  const note = document.createElement("p");
  note.className = "assistant-tag-note";
  note.setAttribute("role", "status");
  note.hidden = true;
  run.message.appendChild(note);
  confirm.onclick = async () => {
    const picked = checks.filter(check => check.checked && !check.disabled);
    note.hidden = false;
    if (!picked.length) {
      note.textContent = "请勾选要确认的标签。";
      scrollAssistant();
      return;
    }
    confirm.disabled = true;
    try {
      await assistantData(`/api/files/${run.fileId}/tags/confirm`, run.token, {
        json: { tags: picked.map(check => check.value) },
      });
      for (const check of picked) {
        check.checked = true;
        check.disabled = true;
      }
      note.textContent = "已确认选中的标签。";
      if (run.token === localStorage.getItem(TOKEN_KEY)) loadTags(run.fileId);
    } catch (error) {
      note.textContent = error.message;
    } finally {
      confirm.disabled = checks.every(check => check.disabled);
      if (run.message.isConnected) scrollAssistant();
    }
  };
}

async function upload() {
  const input = document.getElementById("fileInput");
  if (!input.files.length) { show("请先选择文件", false); return; }
  if (uploading) return;
  const file = input.files[0];
  const token = localStorage.getItem(TOKEN_KEY);
  const userId = currentUserId;

  uploading = true;
  try {
    const sha256 = await uploadHash(file);
    if (file.size > 8 * 1024 * 1024) {
      await uploadChunked(file, input, token, userId, sha256);
      return;
    }
    if (await tryInstantUpload(file, input, token, sha256)) return;

    const { status, data } = await api("/api/files?name=" + encodeURIComponent(file.name), {
      method: "POST",
      body: file,
    }, token);
    if (status === 201) {
      show(`已上传 ${file.name}`, true);
      input.value = "";
      refreshFiles();
    } else {
      show(data.error || "上传失败", false);
    }
  } catch {
    show("网络错误，请重试上传", false);
  } finally {
    uploading = false;
  }
}

async function uploadHash(file) {
  try {
    const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
  } catch {
    return null;
  }
}

async function tryInstantUpload(file, input, token, sha256) {
  if (!sha256) return false;
  try {
    const { status, data } = await api("/api/files/check", {
      json: { sha256, filename: file.name, size_bytes: file.size },
    }, token);
    if (status !== 201 || !data.instant) return false;
    show(`秒传成功 ${file.name}（内容已存在，未重复上传）`, true);
    input.value = "";
    refreshFiles();
    return true;
  } catch {
    return false;
  }
}

const CHUNK_SIZE = 4 * 1024 * 1024;  // 4MB 一片

async function uploadChunked(file, input, token, userId, sha256) {
  const total = Math.ceil(file.size / CHUNK_SIZE);
  const resumeKey = sha256 && userId
    ? "tinydrive_upload:" + JSON.stringify([userId, file.name, file.size, CHUNK_SIZE, sha256])
    : null;
  let upId = resumeKey ? localStorage.getItem(resumeKey) : null;
  let done = new Set();

  if (upId) {
    const { status, data } = await api(`/api/uploads/${upId}`, {}, token);
    if (status === 200 && data.filename === file.name && data.total_size === file.size &&
        data.total_chunks === total && Array.isArray(data.chunks)) {
      done = new Set(data.chunks);
    } else if (status === 404 || status === 200) {
      localStorage.removeItem(resumeKey);
      upId = null;
    } else {
      show(status === 401 ? "登录已过期，请重新登录后续传" :
        (data.error || "无法查询上传进度，请重试"), false);
      return;
    }
  }
  if (!upId) {
    if (await tryInstantUpload(file, input, token, sha256)) return;
    const { status, data } = await api("/api/uploads", {
      json: { filename: file.name, total_size: file.size, total_chunks: total },
    }, token);
    if (status !== 201 || !data.id) { show(data.error || "创建上传任务失败", false); return; }
    upId = data.id;
    if (resumeKey) localStorage.setItem(resumeKey, String(upId));
  }

  for (let i = 0; i < total; i++) {
    if (done.has(i)) continue;
    show(`分片上传中 ${i + 1}/${total} ...`, true);
    const part = file.slice(i * CHUNK_SIZE, (i + 1) * CHUNK_SIZE);
    const { status, data } = await sendChunk(upId, i, part, token);
    if (status !== 201) {
      const hint = resumeKey ? "，重试上传可继续此任务" : "";
      show((data.error || `分片 ${i + 1} 上传失败`) + hint, false);
      return;
    }
  }

  const { status, data } = await api(`/api/uploads/${upId}/complete`, { json: {} }, token);
  if (status === 201) {
    if (resumeKey && localStorage.getItem(resumeKey) === String(upId)) {
      localStorage.removeItem(resumeKey);
    }
    show(`已上传 ${file.name}（${total} 个分片合并）`, true);
    input.value = "";
    refreshFiles();
  } else {
    show(data.error || "合并失败", false);
  }
}

async function sendChunk(upId, index, part, token) {
  let result;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt > 0) await new Promise(resolve => setTimeout(resolve, 250 * attempt));
    result = await api(`/api/uploads/${upId}/chunks/${index}`, {
      method: "PUT", body: part,
    }, token).catch(() => ({ status: 0, data: {} }));
    if (result.status > 0 && result.status < 500 && result.status !== 429) break;
  }
  return result;
}

async function download(id, filename) {
  const token = localStorage.getItem(TOKEN_KEY);
  const resp = await fetch("/api/files/" + id, {
    headers: { "Authorization": "Bearer " + token },
  });
  if (resp.status !== 200) { show("下载失败", false); return; }
  const blob = await resp.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

async function shareFile(id) {
  const { status, data } = await api(`/api/files/${id}/share`, { json: {} });
  if (status === 201) {
    const url = location.origin + data.url;
    const link = document.getElementById("shareUrl");
    link.href = url;
    link.textContent = url;
    document.getElementById("shareResult").hidden = false;
    show("");
    await copyShareLink();
  } else {
    show(data.error || "分享失败", false);
  }
}

async function copyShareLink() {
  const status = document.getElementById("shareStatus");
  const url = document.getElementById("shareUrl").href;
  try {
    await navigator.clipboard.writeText(url);
    status.textContent = "已复制，有效期 1 天";
  } catch {
    status.textContent = "可手动复制下方链接，有效期 1 天";
  }
}

async function removeFile(id) {
  const { status } = await api("/api/files/" + id, { method: "DELETE" });
  if (status === 200) { show("已删除", true); refreshFiles(); }
  else show("删除失败", false);
}

function formatSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function usernameEl() { return document.getElementById("username"); }
function passwordEl() { return document.getElementById("password"); }

// 已有 token 直接进面板
if (localStorage.getItem(TOKEN_KEY)) enterPanel();
