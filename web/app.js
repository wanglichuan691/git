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
let assistantOperation = null;
const conversationRuns = new Map();
const conversationViews = new Map();
const conversationOutcomes = new Map();
let activeConversation = null;
let assistantConversations = [];
let assistantModelAccess = null;
let toastTimer = null;
let workspaceRequest = 0;
let sharesRequest = 0;
const approvedFileQuestions = new Set();
const CONVERSATIONS_API = "/api/ai/conversations";
const ASSISTANT_ACCESS_API = "/api/ai/access";

function show(text, ok) {
  clearTimeout(toastTimer);
  msg.textContent = text;
  msg.classList.toggle("on", Boolean(text));
  if (text) toastTimer = setTimeout(() => msg.classList.remove("on"), ok === false ? 5000 : 3000);
}

function setSignedIn(signedIn) {
  document.getElementById("workspace").classList.toggle("signed-in", signedIn);
  document.getElementById("auth").hidden = signedIn;
  document.getElementById("panel").hidden = !signedIn;
  if (signedIn) applyHash();
  else {
    closeDrawer();
    if (location.hash !== "#/home") location.hash = "#/home";
  }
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
  try {
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401 && path !== "/api/login" && token === localStorage.getItem(TOKEN_KEY)) {
      clearSession();
      show("登录已失效，请重新登录", false);
    }
    return { status: resp.status, data };
  } catch {
    return { status: 0, data: { error: "网络连接失败，请检查网络后重试" } };
  }
}

async function login() {
  const username = usernameEl().value, password = passwordEl().value;
  const { status, data } = await api("/api/login", { json: { username, password } });
  if (status === 200) {
    localStorage.setItem(TOKEN_KEY, data.token);
    await enterPanel();
  } else {
    show(data.error || "登录失败", false);
  }
}

async function register_() {
  const username = usernameEl().value, password = passwordEl().value;
  const { status, data } = await api("/api/register", { json: { username, password } });
  show(status === 201 ? "注册成功，请登录" : (data.error || "注册失败"), status === 201);
}

function clearSession() {
  workspaceRequest++;
  sharesRequest++;
  localStorage.removeItem(TOKEN_KEY);
  currentUserId = null;
  resetAssistant();
  closePreview();
  closeModal();
  driveState.cwd = "root";
  driveState.expanded = new Set(["root"]);
  driveState.uploadTo = null;
  driveState.q = "";
  driveState.tree = [];
  driveState.items = [];
  driveState.trash = [];
  driveState.shares = [];
  driveState.quota = { used: 0, total: 0 };
  driveState.loading = false;
  driveState.loadError = "";
  document.getElementById("qInput").value = "";
  document.getElementById("fileInput").value = "";
  document.getElementById("password").value = "";
  renderDrive();
  renderTrash();
  renderShares();
  syncUploadSelection();
  setSignedIn(false);
}

async function logout() {
  const token = localStorage.getItem(TOKEN_KEY);
  clearSession();
  await api("/api/logout", { method: "POST" }, token);
  show("已退出", true);
}

async function enterPanel() {
  const token = localStorage.getItem(TOKEN_KEY);
  const { status, data } = await api("/api/me", {}, token);
  if (token !== localStorage.getItem(TOKEN_KEY)) return;
  if (status !== 200) {
    clearSession();
    show(data.error || "无法加载账号，请重新登录", false);
    return;
  }
  currentUserId = data.id;
  document.getElementById("who").textContent = data.username;
  document.querySelectorAll("[data-who]").forEach(element => { element.textContent = data.username; });
  resetAssistant();
  setSignedIn(true);
  show("");
  loadAssistantConversations();
  refreshAssistantAccess(token);
  refreshFiles();
}

async function refreshFiles() {
  return loadWorkspace();
}

// 加载已确认/待确认标签，显示在文件名下方
async function loadTags(fileId) {
  if (!document.getElementById("tags-" + fileId)) return;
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
  [/分享|链接|有效期/, "点文件旁的「分享」，把链接复制给对方。有链接就能下载，可以设置有效期和提取码。"],
  [/上传|怎么存|如何存/, "在文件列表上面选好文件，再点「上传」。传完就能在列表里看到。"],
  [/下载/, "点文件旁的「下载」就行，浏览器会按原文件名保存。"],
  [/删除/, "点文件旁的「删除」。文件会先移入回收站，30 天内可以恢复。"],
  [/登录|注册|账号|账户/, "有账号就输用户名和密码，点「登录」。第一次用，先点「注册」。"],
];

function updateAssistantControls() {
  const busy = assistantRun !== null;
  const managing = assistantOperation !== null || conversationRuns.has("");
  assistant.conversation.disabled = managing || assistantConversations.length === 0;
  assistant.newConversation.disabled = managing || assistantConversations.length >= 5;
  assistant.deleteConversation.disabled = managing || !activeConversation;
  assistant.compact.disabled = managing || (activeConversation?.turn_count || 0) < 2;
  document.getElementById("clearChatBtn").disabled = managing || !activeConversation;
  assistant.file.disabled = managing || assistant.file.options.length < 2;
  assistant.model.disabled = managing || assistant.model.options.length < 2;
  assistant.modelFetch.disabled = busy || managing;
  assistant.unlock.hidden = assistantModelAccess?.enabled === true;
  assistant.unlock.disabled = busy || managing;
  assistant.accessSubmit.disabled = busy || managing || assistantModelAccess?.can_activate === false;
  assistant.send.disabled = busy || managing;
  assistant.webSearch.disabled = Boolean(assistant.file.value);
  if (assistant.file.value) assistant.webSearch.checked = false;
  const filename = assistant.file.value ? assistant.file.selectedOptions[0]?.textContent : "";
  document.getElementById("attachChip").hidden = !filename;
  document.getElementById("attachLine").hidden = !filename;
  document.getElementById("attachName").textContent = filename;
  document.getElementById("attachLineName").textContent = filename;
  document.getElementById("modelPill").textContent = assistant.model.value || "未选模型";
  document.getElementById("cfgVal").textContent = `${assistant.model.value || "先获取模型"} · ${filename || "未选文件"}`;
  assistant.question.placeholder = assistant.file.value ? "问所选文件里的内容"
    : assistant.webSearch.checked ? "输入要搜索的问题" : "今天想聊什么？";
  assistant.notice.textContent = assistant.file.value
    ? "文件问答会把相关片段发往中转站。摘要、关键词和标签快捷操作在本机完成。"
    : assistant.webSearch.checked
      ? "仅在需要时调用联网工具，并给出来源。"
      : "记忆按账号隔离，可让对方记住、修改或忘记偏好。";
  for (const button of assistant.prompts.querySelectorAll("button")) {
    button.disabled = busy || managing;
  }
  assistant.cancel.hidden = !busy;
  assistant.cancel.textContent = assistantRun?.taskId ? "取消分析" : "停止回复";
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
  goChat();
  const title = document.getElementById("assistantTitle");
  title.focus({ preventScroll: true });
}

function scrollAssistant() {
  assistant.chat.scrollTop = assistant.chat.scrollHeight;
}

function assistantStreamStatus(run, text) {
  if (!run.message) return;
  const container = run.message.closest(".assistant-reply");
  if (!container) return;
  let status = container.querySelector(".assistant-stream-status");
  if (!text) { status?.remove(); return; }
  if (!status) {
    status = document.createElement("p");
    status.className = "assistant-stream-status";
    status.setAttribute("role", "status");
    container.append(status);
  }
  status.textContent = text;
}

function assistantMessage(text, isUser = false) {
  const wrapper = document.createElement("div");
  wrapper.className = "msg" + (isUser ? " user" : "");
  const avatar = document.createElement("span");
  avatar.className = "avatar" + (isUser ? " me" : "");
  avatar.textContent = isUser ? "我" : "AI";
  const message = document.createElement("div");
  message.className = "bubble assistant-message" + (isUser ? " user" : "");
  if (isUser) message.textContent = text;
  else TinyChat.render(message, text);
  wrapper.append(avatar, message);
  assistant.chat.appendChild(wrapper);
  scrollAssistant();
  return message;
}

function activityTime(value) {
  const seconds = Math.max(0, Math.round(Number(value) || 0));
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

function renderAssistantActivity(message, activity, status = "succeeded") {
  if (!message || !activity) return;
  let container = message.closest(".assistant-reply");
  if (!container) {
    container = document.createElement("div");
    container.className = "assistant-reply";
    message.replaceWith(container);
    container.append(message);
  }
  let details = container.querySelector(".assistant-activity");
  if (!details) {
    details = document.createElement("details");
    details.className = "assistant-activity";
    details.open = status === "pending";
    const heading = document.createElement("summary");
    heading.onclick = () => { details.dataset.touched = "true"; };
    details.append(heading, document.createElement("ol"));
    container.prepend(details);
  }
  const terminal = status !== "pending";
  if (terminal && details.dataset.status === "pending" && !details.dataset.touched) details.open = false;
  details.dataset.status = status;
  const label = status === "pending" ? "思考与执行 · 已用" : status === "failed" ? "未完成 · 用时"
    : status === "canceled" ? "已停止 · 用时" : "思考与执行 · 用时";
  details.querySelector("summary").textContent = `${label} ${activityTime(activity.elapsed_seconds)}`;
  const eventKey = JSON.stringify(activity.events || []);
  if (details.activityEventKey === eventKey) return;
  details.activityEventKey = eventKey;
  const list = details.querySelector("ol");
  list.replaceChildren();
  for (const event of (activity.events || []).slice(0,48)) {
    const row = document.createElement("li");
    const icon = document.createElement("span");
    icon.className = "activity-icon";
    icon.textContent = event.kind === "tool" ? (event.status === "failed" ? "!" : event.status === "running" ? "◌" : "✓") : "·";
    const content = document.createElement("div");
    const title = document.createElement("p");
    const argumentsText = Object.values(event.arguments || {}).join(" · ");
    title.textContent = `${event.title || "处理步骤"}${argumentsText ? `：${argumentsText}` : ""}`;
    const time = document.createElement("small");
    time.textContent = event.duration_ms !== undefined ? `${(event.duration_ms / 1000).toFixed(1)} 秒`
      : activityTime(event.elapsed_seconds);
    title.append(time);
    content.append(title);
    for (const value of new Set([event.goal,event.summary].filter(Boolean))) {
      const summary = document.createElement("p");
      summary.className = "activity-summary";
      summary.textContent = String(value);
      content.append(summary);
    }
    if (Array.isArray(event.steps) && event.steps.length) {
      const steps = document.createElement("ul");
      steps.className = "activity-steps";
      const states = {pending:"待处理",active:"进行中",done:"已完成",blocked:"待核实"};
      for (const step of event.steps.slice(0,5)) {
        if (!step || typeof step !== "object") continue;
        const item = document.createElement("li");
        const state = document.createElement("span");
        state.className = "step-state";
        state.textContent = states[step.status] || states.pending;
        const label = document.createElement("span");
        label.textContent = String(step.title || "");
        item.append(state,label);
        steps.append(item);
      }
      content.append(steps);
    }
    if (event.error) {
      const error = document.createElement("p");
      error.className = "activity-error";
      error.textContent = event.error;
      content.append(error);
    }
    for (const source of (event.sources || []).slice(0,4)) {
      let url;
      try { url = new URL(source.url); } catch { continue; }
      if (!["http:","https:"].includes(url.protocol) || url.username || url.password) continue;
      const link = document.createElement("a");
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.title || url.hostname;
      link.title = url.href;
      content.append(link);
    }
    row.append(icon,content);
    list.append(row);
  }
}

function showAssistantSources(message, documentSource) {
  if (!documentSource) return;
  const follow = message.isConnected && assistant.chat.scrollHeight - assistant.chat.scrollTop - assistant.chat.clientHeight < 64;
  const sources = document.createElement("p");
  sources.className = "assistant-source";
  const lines = documentSource.sources.map(({id, line_start, line_end}) =>
    `[${id}] 第 ${line_start === line_end ? line_start : `${line_start}–${line_end}`} 行`);
  sources.textContent = `参考 · ${documentSource.filename}\n提取文本 ${lines.join("，")}`;
  message.append(sources);
  if (follow) scrollAssistant();
}

function showWebSources(message, items) {
  if (!items?.length) return;
  const follow = message.isConnected && assistant.chat.scrollHeight - assistant.chat.scrollTop - assistant.chat.clientHeight < 64;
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
  if (follow) scrollAssistant();
}

function resetAssistant() {
  for (const run of conversationRuns.values()) { run.canceled = true; run.stream?.stop(); }
  conversationRuns.clear();
  conversationViews.clear();
  conversationOutcomes.clear();
  assistantOperation = null;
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
  const sessions = document.getElementById("sessList");
  sessions.replaceChildren();
  for (const conversation of assistantConversations) {
    assistant.conversation.add(new Option(conversation.title, conversation.id));
    const button = document.createElement("button");
    button.className = "sess" + (String(conversation.id) === id ? " on" : "");
    button.disabled = assistantOperation !== null || conversationRuns.has("");
    const title = document.createElement("span");
    title.className = "sess-t";
    title.textContent = conversation.title;
    const meta = document.createElement("span");
    meta.className = "sess-m";
    const outcome = conversationOutcomes.get(String(conversation.id));
    meta.textContent = conversationRuns.has(String(conversation.id)) ? "正在回复…"
      : outcome ? (outcome.failed ? "回复失败，可重试" : "已停止回复") : `${conversation.turn_count || 0} 轮对话`;
    button.append(title, meta);
    button.onclick = () => chooseAssistantConversation(conversation.id);
    sessions.appendChild(button);
  }
  assistant.conversation.value = id;
  document.getElementById("assistantTitle").textContent = activeConversation?.title || "新对话";
  document.getElementById("sessCount").textContent = `${assistantConversations.length} / 5`;
  const count = `${assistantConversations.length} / 5 个会话`;
  const bytes = activeConversation?.context_bytes;
  assistant.usage.textContent = bytes === undefined ? count : `${count} · ${(bytes / 1024).toFixed(1)} / 256 KiB`;
  const ratio = bytes === undefined ? 0 : Math.min(100, bytes / (256 * 1024) * 100);
  document.getElementById("ctxBar").style.width = `${ratio.toFixed(1)}%`;
  document.getElementById("ctxHint").textContent = `${((bytes || 0) / 1024).toFixed(1)} / 256 KiB · ${count}`;
  updateAssistantControls();
}

function rememberConversation(conversation) {
  if (String(activeConversation?.id) === String(conversation.id)) activeConversation = conversation;
  const index = assistantConversations.findIndex(item => item.id === conversation.id);
  if (index === -1) assistantConversations.unshift(conversation);
  else assistantConversations[index] = conversation;
  updateConversationPicker();
}

function displayAssistantConversation(conversation) {
  if (activeConversation) conversationViews.set(String(activeConversation.id), {
    draft:assistant.question.value, webSearch:assistant.webSearch.checked, model:assistant.model.value,
  });
  activeConversation = conversation;
  assistantRun = conversationRuns.get(String(conversation?.id || "")) || null;
  if (conversation) rememberConversation(conversation);
  else {
    activeConversation = null;
    updateConversationPicker();
  }
  const file = String(conversation?.file_id || "");
  const view = conversationViews.get(String(conversation?.id || ""));
  assistant.question.value = view?.draft || "";
  assistant.webSearch.checked = view?.webSearch || false;
  assistant.file.value = [...assistant.file.options].some(option => option.value === file) ? file : "";
  if (conversation?.model && [...assistant.model.options].some(option => option.value === conversation.model)) {
    assistant.model.value = conversation.model;
  }
  assistant.chat.replaceChildren();
  assistantMessage("在。想聊什么都行，想问文件内容就先在设置里挂个文件。");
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
    renderAssistantActivity(message, turn.activity);
    showAssistantSources(message, turn.document);
    showWebSources(message, turn.web_sources);
  }
  const pending = assistantRun || conversationOutcomes.get(String(conversation?.id || ""));
  const alreadySaved = pending?.finalAnswer && conversation?.turns?.at(-1)?.assistant === pending.finalAnswer;
  if (pending && !alreadySaved) {
    if (pending.userMessage) assistant.chat.append(pending.userMessage.closest(".msg"));
    if (pending.message) assistant.chat.append(pending.message.closest(".msg"));
  }
  updateAssistantControls();
  scrollAssistant();
}

function beginAssistantRun() {
  if (assistantRun) return null;
  assistantRun = { token: localStorage.getItem(TOKEN_KEY), conversationId:String(activeConversation?.id || "") };
  conversationRuns.set(assistantRun.conversationId, assistantRun);
  updateAssistantControls();
  return assistantRun;
}

async function withConversation(runAction) {
  if (assistantOperation) return;
  const run = assistantOperation = {token:localStorage.getItem(TOKEN_KEY), action:true};
  updateConversationPicker();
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
  if (!isCurrentAssistantRun(run)) return;
  if (!run.action) {
    conversationRuns.delete(run.conversationId);
    run.conversationId = String(conversation.id);
    conversationRuns.set(run.conversationId, run);
  }
  displayAssistantConversation(conversation);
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
    discardConversationRun(id);
    conversationViews.delete(String(id));
    assistantConversations = assistantConversations.filter(item => item.id !== id);
    displayAssistantConversation(null);
    if (assistantConversations.length) await openAssistantConversation(assistantConversations[0].id, run);
  });
}

function clearAssistantConversation() {
  if (!activeConversation || !window.confirm("清空当前会话的全部消息和摘要？此操作无法撤销。")) return;
  return withConversation(async run => {
    const cleared = await assistantData(`${CONVERSATIONS_API}/${activeConversation.id}/clear`, run.token, { json: {} });
    if (isCurrentAssistantRun(run)) { discardConversationRun(cleared.id); displayAssistantConversation(cleared); }
  });
}

function compactAssistantConversation() {
  if (!activeConversation || !window.confirm("较早的聊天记录将替换为摘要，最近的问答将保留。压缩后无法还原，是否继续？")) return;
  return withConversation(async run => {
    const { id, context_bytes: before } = activeConversation;
    const compacted = await assistantData(`${CONVERSATIONS_API}/${id}/compact`, run.token, { json: {} });
    if (!isCurrentAssistantRun(run)) return;
    discardConversationRun(id);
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
  const conversation = await assistantData(`${CONVERSATIONS_API}/${run.conversationId}/turns`, run.token, {
    json: { question, answer, kind },
  });
  if (isCurrentAssistantRun(run)) rememberConversation(conversation);
}

function submitAssistantQuestion(event) {
  event.preventDefault();
  if (assistantRun || assistantOperation) return;
  const question = assistant.question.value.trim();
  if (!question) return;
  assistant.question.value = "";
  askAssistant(question);
}

async function askAssistant(question, requestedKind) {
  if (assistantRun || assistantOperation) return;
  const fileId = Number(assistant.file.value);
  const filename = assistant.file.selectedOptions[0]?.textContent;
  const model = assistant.model.value;
  const useWeb = !fileId && assistant.webSearch.checked;
  const helpRequest = /^(?:请问\s*)?(?:怎么|如何|怎样|哪里|可以|能否|能不能|支持|什么|上传中断|网盘(?:怎么|怎样)用)/.test(question)
    || /^(?:文件格式|文件类型|分享链接有效期|断点续传|分片上传|分享|上传|下载|删除|登录|注册)[？?]?$/.test(question);
  const help = !fileId && !useWeb && helpRequest ? helpTopics.find(([pattern]) => pattern.test(question)) : undefined;
  let kind = ["summary", "keywords", "labels"].includes(requestedKind) ? requestedKind : undefined;
  if (!kind) {
    if (help) kind = "help";
    else if (/^(?:提取关键词|提取关键字)[。？！?]?$/.test(question)) kind = "keywords";
    else if (/^查看分类和标签[。？！?]?$/.test(question)) kind = "labels";
    else if (/^(?:总结文件|文件摘要)[。？！?]?$/.test(question)) kind = "summary";
    else if (/^分析文件[。？！?]?$/.test(question)) kind = "overview";
  }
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
    conversationOutcomes.delete(run.conversationId);
    run.userMessage = assistantMessage(question, true);
    if (kind === "help") {
      run.message = assistantMessage("正在读取操作说明…");
      await saveAssistantTurn(run, question, help[1], "help");
      if (isCurrentAssistantRun(run)) TinyChat.render(run.message, help[1]);
    } else if (kind) {
      run.fileId = fileId;
      run.filename = filename;
      await analyzeForAssistant(kind, run, question);
    } else {
      await replyFromModel(question, run, model, fileId, useWeb);
    }
  } catch (error) {
    if (isCurrentAssistantRun(run)) {
      run.failed = true;
      run.stream?.stop();
      if (run.message) {
        TinyChat.render(run.message, run.draft || error.message);
        if (run.draft) assistantStreamStatus(run, `答复未完成：${error.message} 已保留收到的内容。`);
      }
      else assistantMessage(error.message);
      renderAssistantActivity(run.message, run.activity, "failed");
      if (assistantRun === run && !assistant.question.value) assistant.question.value = question;
    }
  } finally {
    finishAssistantRun(run);
  }
}

async function assistantData(path, token, opts = {}, expected = 200) {
  opts.signal ||= AbortSignal.timeout(15000);
  const { status, data } = await api(path, opts, token);
  if (status !== expected) {
    const message = status === 401 ? "登录已失效，请重新登录。" : data.error;
    throw Object.assign(new Error(message || "请求失败，请稍后重试。"), { status });
  }
  return data;
}

function isCurrentAssistantRun(run) {
  return !run.canceled && run.token === localStorage.getItem(TOKEN_KEY) &&
    (run.action ? assistantOperation === run : conversationRuns.get(run.conversationId) === run);
}

function finishAssistantRun(run) {
  run.stream?.stop();
  if (run.action) {
    if (assistantOperation !== run) return;
    assistantOperation = null;
  } else {
    if (conversationRuns.get(run.conversationId) !== run) return;
    conversationRuns.delete(run.conversationId);
    if (run.failed) conversationOutcomes.set(run.conversationId, run);
    if (assistantRun === run) assistantRun = null;
  }
  updateConversationPicker();
  updateAssistantControls();
}

function discardConversationRun(id) {
  conversationOutcomes.delete(String(id));
  const run = conversationRuns.get(String(id));
  if (!run) return;
  run.canceled = true;
  run.stream?.stop();
  conversationRuns.delete(String(id));
  if (assistantRun === run) assistantRun = null;
  if (run.relayId) api(`/api/ai/chat/${run.relayId}/cancel`, {json:{}}, run.token);
  if (run.taskId) api(`/api/ai/tasks/${run.taskId}/cancel`, {json:{}}, run.token);
}

function assistantOutputStream(run) {
  if (!run.stream) {
    let follow = false;
    run.stream = TinyChat.createStream(run.message, {
      visible:() => run.message.isConnected && String(activeConversation?.id) === run.conversationId,
      beforeRender:() => {
        follow = run.message.isConnected && assistant.chat.scrollHeight - assistant.chat.scrollTop - assistant.chat.clientHeight < 64;
      },
      afterRender:() => { if (follow) scrollAssistant(); },
    });
  }
  return run.stream;
}

async function relayJob(path, payload, run) {
  const { task_id: id } = await assistantData(path, run.token, { json: payload }, 202);
  run.relayId = id;
  if (run.canceled) { await api(`/api/ai/chat/${id}/cancel`, {json:{}}, run.token); return null; }
  updateConversationPicker();
  const started = performance.now();
  let budget = (payload.file_id ? 180 : payload.web_search ? 140 : 100) * 1000;
  let interval = 0;
  while (performance.now() - started < budget) {
    if (!isCurrentAssistantRun(run)) return null;
    if (interval) await new Promise(resolve => setTimeout(resolve, interval));
    if (!isCurrentAssistantRun(run)) return null;
    const result = await assistantData(`/api/ai/chat/${id}`, run.token);
    if (!isCurrentAssistantRun(run)) return null;
    const follow = run.message?.isConnected && assistant.chat.scrollHeight - assistant.chat.scrollTop - assistant.chat.clientHeight < 64;
    if (Number.isFinite(result.timeout_seconds)) budget = Math.max(budget, Math.min(300, result.timeout_seconds + 10) * 1000);
    run.activity = result.activity || {elapsed_seconds:result.elapsed_seconds || (performance.now()-started)/1000,events:[]};
    renderAssistantActivity(run.message, run.activity, result.status);
    if (result.draft) run.draft = result.draft;
    if (result.status === "failed") throw new Error(result.error);
    if (result.status === "canceled") throw new Error("本次回复已停止。");
    if (result.status === "succeeded") return result;
    if (run.message) {
      const stages = {queued:"正在排队…",planning:"正在分析问题与安排步骤…",reasoning:"模型正在分析问题…",resuming:"正在从断点继续输出…",assessing:"正在检查查询结果…",generating:"正在整理答复…",searching:"正在查找资料…",reading:"正在读取文件…",reviewing:"正在核对来源与答复…"};
      const modelIdle = Number(result.model_idle_seconds);
      const waiting = Number.isFinite(modelIdle) && modelIdle >= 15 && ["reasoning","generating","resuming"].includes(result.stage);
      if (result.draft) assistantOutputStream(run).push(result.draft);
      else if (!run.draft) TinyChat.render(run.message, (waiting ? `等待模型继续返回（距上次数据 ${Math.round(modelIdle)} 秒）…` : stages[result.stage]) || "正在处理…");
      if (result.draft) {
        const idle = Number(result.output_idle_seconds) || 0;
        assistantStreamStatus(run, result.stage === "resuming" ? "输出中断，正在从断点继续…"
          : idle >= 10 ? `已收到 ${result.output_chars || result.draft.length} 字，等待后续内容（${Math.round(idle)} 秒）…` : "正在输出…");
      }
    }
    if (follow) scrollAssistant();
    // Poll quickly only while text is arriving; the frame buffer smooths network bursts.
    interval = result.draft && (Number(result.output_idle_seconds) || 0) < 3
      ? Math.max(250, conversationRuns.size * 80) : 1000;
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
  run.activity = {elapsed_seconds:0,events:[{kind:"stage",title:fileId ? "正在读取所选文件" : "正在提交问题",elapsed_seconds:0}]};
  renderAssistantActivity(run.message, run.activity, "pending");
  scrollAssistant();
  const payload = { conversation_id: run.conversationId, model, message: question };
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
  run.finalAnswer = result.answer;
  rememberConversation(result.conversation);
  await assistantOutputStream(run).finish(result.answer);
  if (!isCurrentAssistantRun(run)) return;
  assistantStreamStatus(run, "");
  renderAssistantActivity(run.message, result.activity || run.activity);
  showAssistantSources(run.message, result.document);
  showWebSources(run.message, result.web_sources);
}

async function waitForAssistantTask(run) {
  const created = await assistantData("/api/ai/tasks", run.token, {
    json: { type: "summarize", file_ids: [run.fileId] },
  }, 201);
  if (!isCurrentAssistantRun(run)) {
    if (!created.cached) await api(`/api/ai/tasks/${created.task_id}/cancel`, {json:{}}, run.token);
    return;
  }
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
  if (!run || run.canceling) return;
  discardConversationRun(run.conversationId);
  if (run.message) {
    TinyChat.render(run.message, run.draft || (run.taskId ? "已停止本次分析。" : "已停止本次回复。"));
    if (run.draft) assistantStreamStatus(run, "已停止回复，已保留收到的内容。");
  }
  renderAssistantActivity(run.message, run.activity, "canceled");
  conversationOutcomes.set(run.conversationId, run);
  updateConversationPicker();
  updateAssistantControls();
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
  TinyChat.render(run.message, lines.join("\n"));
  if (!showLabels) return lines.join("\n");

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

function syncUploadSelection() {
  const input = document.getElementById("fileInput");
  const name = document.getElementById("pickName");
  name.textContent = input.files.length === 1 ? input.files[0].name
    : input.files.length ? `已选择 ${input.files.length} 个文件` : "未选择文件";
  name.classList.toggle("is-empty", !input.files.length);
  document.getElementById("uploadBtn").disabled = uploading || !input.files.length;
  document.getElementById("uploadBtn").textContent = uploading ? "上传中…" : "上传";
  document.getElementById("pickBtn").disabled = uploading;
  document.getElementById("uploadTarget").disabled = uploading;
}

async function upload() {
  const input = document.getElementById("fileInput");
  if (!input.files.length) { show("请先选择文件", false); return; }
  if (uploading) return;
  const files = Array.from(input.files);
  const token = localStorage.getItem(TOKEN_KEY);
  const parentId = document.getElementById("uploadTarget").value === "root"
    ? 0 : Number(numericId(document.getElementById("uploadTarget").value));
  uploading = true;
  syncUploadSelection();
  try {
    const failures = [];
    for (const file of files) {
      if (token !== localStorage.getItem(TOKEN_KEY)) return;
      if (!await uploadOne(file, parentId)) failures.push({file, error:msg.textContent});
    }
    if (token !== localStorage.getItem(TOKEN_KEY)) return;
    if (failures.length) {
      const remaining = new DataTransfer();
      failures.forEach(({file}) => remaining.items.add(file));
      input.files = remaining.files;
    } else input.value = "";
    await loadWorkspace();
    if (failures.length) show(`${failures.map(({file,error}) => error || `${file.name} 上传失败`).join("；")}。已保留选择，可重试`, false);
  } finally {
    uploading = false;
    syncUploadSelection();
  }
}

async function uploadOne(file, parentId) {
  const token = localStorage.getItem(TOKEN_KEY);
  const userId = currentUserId;
  try {
    if (file.size > 200 * 1024 * 1024) throw new Error("单文件上限 200 MB");
    const sha256 = await uploadHash(file);
    if (file.size > 8 * 1024 * 1024) {
      return await uploadChunked(file, fileInput, token, userId, sha256, parentId);
    }
    if (await tryInstantUpload(file, fileInput, token, sha256, parentId)) return true;
    const { status, data } = await api("/api/files?name=" + encodeURIComponent(file.name) + `&parent_id=${parentId}`, {
      method: "POST", body: file,
    }, token);
    if (status !== 201) throw Object.assign(new Error(data.error || "上传失败"), {status});
    show(`已上传 ${file.name}`, true);
    return true;
  } catch (error) {
    if (error.status === 409) {
      return resolveUploadConflict(file, parentId, token);
    }
    show(`${file.name}：${error.message || "上传失败，请重试"}`, false);
    return false;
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

async function tryInstantUpload(file, input, token, sha256, parentId = 0) {
  if (!sha256) return false;
  const { status, data } = await api("/api/files/check", {
    json: { sha256, filename: file.name, size_bytes: file.size, parent_id: parentId },
  }, token);
  if (status === 201 && data.instant) {
    show(`秒传成功 ${file.name}（内容已存在，未重复上传）`, true);
    return true;
  }
  if (status !== 200) throw Object.assign(new Error(data.error || "秒传检查失败"), {status});
  return false;
}

async function resolveUploadConflict(file, parentId, token) {
  const { status, data } = await api(`/api/items?parent=${parentId}&type=all`, {}, token);
  if (status !== 200) { show(data.error || "无法检查重名文件", false); return false; }
  const existing = data.items.find(item => item.name.toLocaleLowerCase() === file.name.toLocaleLowerCase());
  return new Promise(resolve => {
    let settled = false;
    const finish = result => { if (!settled) { settled = true; resolve(result); } };
    openModal({
      title: "同目录已有同名项",
      body: `<p>「${escapeHtml(file.name)}」已存在。可输入新名称，或覆盖已有文件。</p><input class="input" id="uploadRename" value="${escapeHtml(file.name)}"><label class="check"><input type="checkbox" id="uploadOverwrite" ${existing?.type === "file" ? "" : "disabled"}>覆盖已有文件（旧文件移入回收站）</label>`,
      ok: "继续上传",
      onOk: async () => {
        const overwrite = document.getElementById("uploadOverwrite").checked;
        const name = document.getElementById("uploadRename").value.trim();
        if (!name || (!overwrite && name === file.name)) { show("请输入不同的文件名，或选择覆盖", false); return false; }
        if (overwrite && existing) {
          const deleted = await api(`/api/items/${existing.id}`, {method: "DELETE"}, token);
          if (deleted.status !== 200) { show(deleted.data.error || "无法覆盖文件", false); return false; }
        }
        const result = await uploadOne(new File([file], overwrite ? file.name : name, {type:file.type}), parentId);
        finish(result);
      },
    });
    document.getElementById("modalCancel").onclick = () => { closeModal(); finish(false); };
    document.getElementById("modalX").onclick = () => { closeModal(); finish(false); };
    document.getElementById("modalScrim").onclick = () => { closeModal(); finish(false); };
    modalOnClose = () => finish(false);
  });
}

const CHUNK_SIZE = 4 * 1024 * 1024;  // 4MB 一片

async function uploadChunked(file, input, token, userId, sha256, parentId = 0) {
  const total = Math.ceil(file.size / CHUNK_SIZE);
  const resumeKey = sha256 && userId
    ? "tinydrive_upload:" + JSON.stringify([userId, parentId, file.name, file.size, CHUNK_SIZE, sha256])
    : null;
  let upId = resumeKey ? localStorage.getItem(resumeKey) : null;
  let done = new Set();

  if (upId) {
    const { status, data } = await api(`/api/uploads/${upId}`, {}, token);
    if (status === 200 && data.filename === file.name && data.total_size === file.size &&
        data.total_chunks === total && data.parent_id === parentId && Array.isArray(data.chunks)) {
      done = new Set(data.chunks);
    } else if (status === 404 || status === 200) {
      localStorage.removeItem(resumeKey);
      upId = null;
    } else {
      show(status === 401 ? "登录已过期，请重新登录后续传" :
        (data.error || "无法查询上传进度，请重试"), false);
      return false;
    }
  }
  if (!upId) {
    if (await tryInstantUpload(file, input, token, sha256, parentId)) return true;
    const { status, data } = await api("/api/uploads", {
      json: { filename: file.name, total_size: file.size, total_chunks: total, parent_id: parentId },
    }, token);
    if (status !== 201 || !data.id) throw Object.assign(new Error(data.error || "创建上传任务失败"), {status});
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
      return false;
    }
  }

  const { status, data } = await api(`/api/uploads/${upId}/complete`, { json: {} }, token);
  if (status === 201) {
    if (resumeKey && localStorage.getItem(resumeKey) === String(upId)) {
      localStorage.removeItem(resumeKey);
    }
    show(`已上传 ${file.name}（${total} 个分片合并）`, true);
    return true;
  } else {
    throw Object.assign(new Error(data.error || "合并失败"), {status});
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
  try {
    const token = localStorage.getItem(TOKEN_KEY);
    const {status, data} = await apiBlob(`/api/files/${id}`, token);
    if (status !== 200) throw new Error(data.error || "下载失败");
    const a = document.createElement("a");
    const url = URL.createObjectURL(data);
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { show(error.message || "下载失败，请检查网络", false); }
}

function formatSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  if (n < 1024 ** 3) return (n / 1024 / 1024).toFixed(1) + " MB";
  return (n / 1024 ** 3).toFixed(1) + " GB";
}

function fileKind(filename) {
  const extension = filename.split(".").pop().toLowerCase();
  if (["deb", "exe", "dmg", "apk", "zip", "tar", "gz", "rar"].includes(extension)) return "deb";
  if (extension === "pdf") return "pdf";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(extension)) return "img";
  if (["md", "markdown", "txt"].includes(extension)) return "md";
  return "other";
}

function fileExtension(filename) {
  return filename.split(".").pop().slice(0, 4).toUpperCase();
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

const driveState = {
  cwd: "root",
  expanded: new Set(["root"]),
  uploadTo: null,
  q: "",
  type: "all",
  sortKey: "mtime",
  sortDir: "desc",
  mode: "list",
  tree: [],
  items: [],
  trash: [],
  shares: [],
  quota: { used: 0, total: 0 },
  previewId: null,
  previewUrl: null,
  highlightId: null,
  loading: false,
  loadError: "",
};

function driveId(id) {
  return id === "root" ? "root" : String(id);
}

function numericId(id) {
  return String(id).replace(/^[fd]/, "") || "0";
}

function findDriveItem(id) {
  return driveState.items.find(item => item.id === id);
}

function folderName(id) {
  if (id === "root") return "全部文件";
  return driveState.tree.find(folder => folder.id === id)?.name || "未知目录";
}

function parentChain(id) {
  const chain = [];
  let current = id;
  for (let depth = 0; current !== "root" && depth < 1000; depth++) {
    const folder = driveState.tree.find(item => item.id === current);
    if (!folder) break;
    chain.unshift(folder);
    current = folder.parent_id || "root";
  }
  return chain;
}

function ensureExpanded(id) {
  for (const folder of parentChain(id)) driveState.expanded.add(folder.id);
  driveState.expanded.add("root");
}

async function loadWorkspace({itemsOnly = false} = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) return;
  const request = ++workspaceRequest;
  const shareVersion = itemsOnly ? sharesRequest : ++sharesRequest;
  const cwd = driveState.cwd;
  driveState.loading = true;
  driveState.loadError = "";
  renderFiles();
  const [files, tree, items, quota, trash, shares] = await Promise.all([
    itemsOnly ? {status:200, data:{files:null}} : api("/api/files", {}, token),
    itemsOnly ? {status:200, data:{folders:driveState.tree}} : api("/api/tree", {}, token),
    api(`/api/items?parent=${cwd === "root" ? 0 : numericId(cwd)}&q=${encodeURIComponent(driveState.q)}&type=${driveState.type}&sort=${driveState.sortKey}&order=${driveState.sortDir}`, {}, token),
    itemsOnly ? {status:200, data:driveState.quota} : api("/api/quota", {}, token),
    itemsOnly ? {status:200, data:{batches:driveState.trash}} : api("/api/trash", {}, token),
    itemsOnly ? {status:200, data:{shares:driveState.shares}} : api("/api/shares", {cache:"no-store"}, token),
  ]);
  if (request !== workspaceRequest || token !== localStorage.getItem(TOKEN_KEY)) return;
  driveState.loading = false;
  if (tree.status === 200) driveState.tree = tree.data.folders;
  if (items.status === 404 && cwd !== "root" && tree.status === 200 && !driveState.tree.some(folder => folder.id === cwd)) {
    driveState.cwd = "root";
    driveState.uploadTo = null;
    return loadWorkspace();
  }
  if (files.status === 200 && files.data.files) setAssistantFiles(files.data.files);
  if (items.status === 200) driveState.items = items.data.items;
  else driveState.loadError = items.data.error || "加载失败，请重试";
  if (quota.status === 200) driveState.quota = quota.data;
  if (trash.status === 200) driveState.trash = trash.data.batches;
  if (shares.status === 200 && shareVersion === sharesRequest) driveState.shares = shares.data.shares;
  const failure = [files, tree, items, quota, trash, shares].find(response => response.status !== 200);
  if (failure) show(failure.data.error || "部分数据加载失败，请重试", false);
  if (driveState.uploadTo && driveState.uploadTo !== "root" && !driveState.tree.some(folder => folder.id === driveState.uploadTo)) driveState.uploadTo = null;
  renderDrive();
  renderTrash();
  renderShares();
}

function renderTree() {
  const rows = [];
  const draw = (id, name, depth, count, root) => {
    const open = driveState.expanded.has(id);
    const children = id === "root"
      ? driveState.tree.filter(folder => !folder.parent_id)
      : driveState.tree.filter(folder => folder.parent_id === id);
    const active = driveState.cwd === id;
    rows.push(`<div class="tree-row ${active ? "on" : ""}" data-id="${id}" style="padding-left:${6 + depth * 14}px">
      <button class="tr-caret ${children.length ? "" : "is-leaf"}" data-caret="${id}" aria-label="${open ? "收起" : "展开"}">${children.length ? (open ? "▾" : "▸") : "·"}</button>
      <span class="ti">${root ? "▦" : "▰"}</span><button class="tn" data-enter="${id}" title="${escapeHtml(name)}">${escapeHtml(name)}</button>
      <span class="tc">${count || ""}</span></div>`);
    if (open) children.forEach(folder => draw(folder.id, folder.name, depth + 1, folder.count, false));
  };
  draw("root", "全部文件", 0, driveState.tree.filter(folder => !folder.parent_id).length, true);
  document.getElementById("tree").innerHTML = rows.join("");
}

function renderCrumbs() {
  const chain = parentChain(driveState.cwd);
  const parts = [`<button class="crumb ${chain.length ? "" : "cur"}" data-id="root">全部文件</button>`];
  chain.forEach((folder, index) => {
    parts.push('<span class="sep">/</span>');
    parts.push(`<button class="crumb ${index === chain.length - 1 ? "cur" : ""}" data-id="${folder.id}">${escapeHtml(folder.name)}</button>`);
  });
  document.getElementById("crumbs").innerHTML = parts.join("");
}

function kindOf(name) {
  const ext = name.split(".").pop().toLowerCase();
  if (["md", "markdown"].includes(ext)) return "md";
  if (ext === "pdf") return "pdf";
  if (["doc", "docx", "rtf", "txt", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "csv"].includes(ext)) return "doc";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"].includes(ext)) return "img";
  if (["js", "mjs", "ts", "tsx", "json", "py", "java", "go", "sh", "css", "html", "sql", "yml", "yaml"].includes(ext)) return "code";
  if (["zip", "rar", "7z", "tar", "gz", "deb", "exe", "dmg", "apk"].includes(ext)) return "zip";
  return "other";
}

function badgeText(item) {
  if (item.type === "folder") return "📁";
  return item.name.split(".").pop().slice(0, 4).toUpperCase();
}

function formatTime(value) {
  if (!value) return "—";
  const date = new Date(value.replace(" ", "T") + (value.includes("T") ? "" : "Z"));
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function rowHtml(item) {
  const kind = item.type === "folder" ? "folder" : kindOf(item.name);
  return `<div class="tr ${driveState.highlightId === item.id ? "on" : ""}" data-id="${item.id}">
    <div class="file-cell"><span class="fic ${kind}">${item.type === "folder" ? "📁" : badgeText(item)}</span>
      <span class="fname" data-open="${item.id}" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}${driveState.q ? `<span class="fpath">${escapeHtml(item.path || "全部文件")}</span>` : ""}</span></div>
    <span class="fsize">${item.type === "folder" ? "文件夹" : formatSize(item.size)}</span>
    <span class="fmtime">${formatTime(item.mtime)}</span>
    <div class="acts"><button class="act act-ghost" data-act="${item.type === "folder" ? "open" : "preview"}">${item.type === "folder" ? "打开" : "预览"}</button>
      ${item.type === "file" ? '<button class="act act-primary" data-act="ask">问 AI</button>' : ""}<button class="act act-blue" data-act="share">分享</button>
      <button class="act act-icon" data-act="more" aria-label="更多">⋯</button></div></div>`;
}

function cardHtml(item) {
  const kind = item.type === "folder" ? "folder" : kindOf(item.name);
  return `<div class="card" data-id="${item.id}"><button class="more" data-act="more">⋯</button>
    <span class="fic ${kind}">${item.type === "folder" ? "📁" : badgeText(item)}</span>
    <span class="card-name" data-open="${item.id}">${escapeHtml(item.name)}</span>
    <span class="card-meta">${item.type === "folder" ? "文件夹" : formatSize(item.size)} · ${formatTime(item.mtime)}</span></div>`;
}

function renderFiles() {
  const status = document.getElementById("workspaceStatus");
  status.hidden = !driveState.loading && !driveState.loadError;
  status.replaceChildren();
  if (!status.hidden) {
    status.append(document.createTextNode(driveState.loading ? "正在加载…" : driveState.loadError + " "));
    if (driveState.loadError) {
      const retry = document.createElement("button");
      retry.className = "btn btn-ghost sm";
      retry.textContent = "重试";
      retry.onclick = loadWorkspace;
      status.append(retry);
    }
  }
  document.getElementById("fileRows").innerHTML = driveState.items.map(rowHtml).join("");
  document.getElementById("gridWrap").innerHTML = driveState.items.map(cardHtml).join("");
  document.getElementById("listWrap").hidden = driveState.mode !== "list" || driveState.loading || Boolean(driveState.loadError);
  document.getElementById("gridWrap").hidden = driveState.mode !== "grid" || driveState.loading || Boolean(driveState.loadError);
  document.getElementById("fileEmpty").hidden = driveState.items.length > 0 || driveState.loading || Boolean(driveState.loadError);
  document.getElementById("fileEmpty").innerHTML = driveState.q
    ? "<b>没有匹配的文件</b>换个关键词，或清空搜索再试试"
    : "<b>这里还没有内容</b>拖一个文件上来，或先建个文件夹";
  document.getElementById("panelTitle").textContent = driveState.q ? "搜索结果" : "文件列表";
  const total = driveState.items.filter(item => item.type === "file").reduce((sum, item) => sum + item.size, 0);
  document.getElementById("fileCount").textContent = `${driveState.items.length} 项 · ${formatSize(total)}`;
  document.getElementById("clearQ").hidden = !driveState.q;
  document.getElementById("trashNum").textContent = driveState.trash.length;
  document.getElementById("shareNum").textContent = driveState.shares.length;

}

function renderUploadTarget() {
  const select = document.getElementById("uploadTarget");
  const options = ['<option value="root">全部文件</option>'];
  const walk = (parent, depth) => {
    driveState.tree.filter(folder => (folder.parent_id || "root") === parent).forEach(folder => {
      options.push(`<option value="${folder.id}">${"　".repeat(depth + 1)}${escapeHtml(folder.name)}</option>`);
      walk(folder.id, depth + 1);
    });
  };
  walk("root", 0);
  select.innerHTML = options.join("");
  select.value = driveState.uploadTo || driveState.cwd;
}

function renderDrive() {
  renderTree();
  renderCrumbs();
  renderFiles();
  renderUploadTarget();
  const { used, total } = driveState.quota;
  document.getElementById("quotaUsed").textContent = `${formatSize(used)} /`;
  document.getElementById("quotaTotal").textContent = formatSize(total);
  document.getElementById("quotaBar").style.width = `${total ? Math.min(100, used / total * 100).toFixed(1) : 0}%`;
}

async function navTo(id) {
  driveState.cwd = id;
  driveState.uploadTo = null;
  driveState.q = "";
  document.getElementById("qInput").value = "";
  ensureExpanded(id);
  await loadWorkspace();
}

let modalOnClose = null;

function openModal({ title, body, ok = "确定", cancel = "取消", hideOk = false, hideCancel = false, onOk = null }) {
  modalOnClose = null;
  document.getElementById("modalCancel").onclick = closeModal;
  document.getElementById("modalX").onclick = closeModal;
  document.getElementById("modalScrim").onclick = closeModal;
  document.getElementById("modalBody").onclick = null;
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = body;
  const okButton = document.getElementById("modalOk");
  okButton.disabled = false;
  okButton.textContent = ok;
  okButton.hidden = hideOk;
  const cancelButton = document.getElementById("modalCancel");
  cancelButton.textContent = cancel;
  cancelButton.hidden = hideCancel;
  okButton.onclick = async () => {
    if (!onOk) return closeModal();
    okButton.disabled = true;
    try {
      const result = await onOk();
      if (result !== false) closeModal();
    } catch (error) {
      show(error.message || "操作失败", false);
    } finally {
      okButton.disabled = false;
    }
  };
  document.getElementById("modal").classList.add("on");
  document.getElementById("modalScrim").classList.add("on");
  closeCtx();
}

function closeModal() {
  const onClose = modalOnClose;
  modalOnClose = null;
  onClose?.();
  document.getElementById("modal").classList.remove("on");
  document.getElementById("modalScrim").classList.remove("on");
}

function openNewFolder() {
  openModal({
    title: "新建文件夹",
    body: `<label class="field"><span class="field-label">名称</span><input class="input" id="nfInput" value="新建文件夹" maxlength="40"><span class="field-hint">位置：${escapeHtml(folderName(driveState.cwd))}</span></label>`,
    ok: "创建",
    onOk: async () => {
      const name = document.getElementById("nfInput").value.trim();
      if (!name) return show("名称不能为空", false), false;
      const { status, data } = await api("/api/folders", {
        json: { name, parent_id: driveState.cwd === "root" ? 0 : Number(numericId(driveState.cwd)) },
      });
      if (status !== 201) return show(data.error || "创建失败", false), false;
      await loadWorkspace();
      show("文件夹已创建", true);
    },
  });
}

function openRename(id) {
  const item = findDriveItem(id);
  if (!item) return;
  openModal({
    title: "重命名",
    body: `<label class="field"><span class="field-label">名称</span><input class="input" id="rnInput" value="${escapeHtml(item.name)}" maxlength="80"></label>`,
    ok: "保存",
    onOk: async () => {
      const name = document.getElementById("rnInput").value.trim();
      if (!name) return show("名称不能为空", false), false;
      const { status, data } = await api(`/api/items/${id}`, {
        method: "PATCH", json: { name, parent_id: item.parent_id ? Number(numericId(item.parent_id)) : 0 },
      });
      if (status !== 200) return show(data.error || "重命名失败", false), false;
      await loadWorkspace();
      if (driveState.previewId === id) document.getElementById("pvName").textContent = name;
      show("已重命名", true);
    },
  });
}

function openMove(id) {
  const item = findDriveItem(id);
  if (!item) return;
  const banned = new Set([id]);
  let options;
  const walk = (parent, depth) => {
    driveState.tree.filter(folder => (folder.parent_id || "root") === parent && !banned.has(folder.id)).forEach(folder => {
      options.push(`<option value="${folder.id}">${"　".repeat(depth + 1)}${escapeHtml(folder.name)}</option>`);
      walk(folder.id, depth + 1);
    });
  };
  const renderTargets = selected => {
    options = ['<option value="root">全部文件</option>'];
    walk("root", 0);
    const select = document.getElementById("mvSel");
    select.innerHTML = options.join("");
    select.value = selected || "root";
  };
  openModal({
    title: "移动到",
    body: `<div class="field"><span class="field-label">目标文件夹</span><select id="mvSel"></select></div>
      <div class="field"><label class="field-label" for="mvFolderName">在目标位置新建文件夹</label><div class="row"><input class="input" id="mvFolderName" placeholder="新文件夹名称" maxlength="40"><button type="button" class="btn btn-ghost sm" id="mvCreateFolder">新建文件夹</button></div><span class="field-hint" id="mvFolderStatus" role="status"></span></div>`,
    ok: "移动",
    onOk: async () => {
      const target = document.getElementById("mvSel").value;
      const { status, data } = await api(`/api/items/${id}`, {
        method: "PATCH", json: { name: item.name, parent_id: target === "root" ? 0 : Number(numericId(target)) },
      });
      if (status !== 200) return show(data.error || "移动失败", false), false;
      await loadWorkspace();
      show(`已移动到「${folderName(target)}」`, true);
    },
  });
  renderTargets("root");
  document.getElementById("mvCreateFolder").onclick = async () => {
    const input = document.getElementById("mvFolderName");
    const button = document.getElementById("mvCreateFolder");
    const status = document.getElementById("mvFolderStatus");
    const target = document.getElementById("mvSel").value;
    const name = input.value.trim();
    if (!name) { status.textContent = "请输入文件夹名称"; input.focus(); return; }
    button.disabled = true;
    document.getElementById("modalOk").disabled = true;
    status.textContent = "正在创建…";
    try {
      const result = await api("/api/folders", {json:{name,parent_id:target === "root" ? 0 : Number(numericId(target))}});
      if (result.status !== 201) throw new Error(result.data.error || "创建失败，请重试");
      await loadWorkspace();
      if (!button.isConnected) return;
      renderTargets(result.data.id);
      input.value = "";
      status.textContent = `已创建「${name}」，点击「移动」即可移入`;
    } catch (error) {
      if (status.isConnected) status.textContent = error.message;
    } finally {
      if (button.isConnected) { button.disabled = false; document.getElementById("modalOk").disabled = false; }
    }
  };
  document.getElementById("mvFolderName").onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); document.getElementById("mvCreateFolder").click(); }
  };
}

function confirmDelete(id) {
  const item = findDriveItem(id);
  if (!item) return;
  openModal({
    title: "移入回收站",
    body: `<p class="warn-text">「${escapeHtml(item.name)}」及其子内容将移到回收站，<b>30 天内可整批恢复</b>。</p>`,
    ok: "移入回收站",
    onOk: async () => {
      const { status, data } = await api(`/api/items/${id}`, { method: "DELETE" });
      if (status !== 200) return show(data.error || "删除失败", false), false;
      if (driveState.previewId === id) closePreview();
      await loadWorkspace();
      show("已移入回收站，可在 30 天内恢复", true);
    },
  });
}

function openCtx(anchor, id) {
  const item = findDriveItem(id);
  if (!item) return;
  const menu = document.getElementById("ctxMenu");
  menu.innerHTML = `${item.type === "file" ? '<button data-c="download">下载</button>' : ""}
    <button data-c="rename">重命名</button><button data-c="move">移动到…</button><button data-c="share">分享</button>
    <div class="hr"></div><button data-c="delete" class="danger">移入回收站</button>`;
  menu.classList.add("on");
  const rect = anchor.getBoundingClientRect();
  const width = menu.offsetWidth, height = menu.offsetHeight;
  menu.style.left = `${Math.max(10, Math.min(window.innerWidth - width - 10, rect.right - width))}px`;
  menu.style.top = `${Math.max(10, rect.bottom + height + 6 > window.innerHeight ? rect.top - height - 6 : rect.bottom + 6)}px`;
  menu.dataset.id = id;
}

function closeCtx() {
  document.getElementById("ctxMenu").classList.remove("on");
}

function renderTrash() {
  document.getElementById("trashRows").innerHTML = driveState.trash.map(batch => `<div class="tr" data-id="${batch.batch_id}">
    <div class="file-cell"><span class="fic other">DEL</span><span class="fname" style="cursor:default">${escapeHtml(batch.root_name)}</span></div>
    <span class="fpath tags" title="${escapeHtml(batch.original_path || "全部文件")}">${escapeHtml(batch.original_path || "全部文件")} · ${batch.item_count} 项</span><span class="fmtime">${formatTime(batch.deleted_at)}</span>
    <span class="days ${batch.days_left <= 7 ? "warn" : ""}">${batch.days_left > 0 ? `${batch.days_left} 天` : "即将清除"}</span>
    <div class="acts"><button class="act act-blue" data-tact="restore">恢复</button><button class="act act-del" data-tact="purge">彻底删除</button></div></div>`).join("");
  document.getElementById("trashEmpty").hidden = driveState.trash.length > 0;
  document.getElementById("trashNum").textContent = driveState.trash.length;
}

async function restoreBatch(id) {
  const { status, data } = await api(`/api/trash/${id}/restore`, { json: {} });
  if (status !== 200) return show(data.error || "恢复失败", false);
  await loadWorkspace();
  show("已整批恢复", true);
}

function purgeBatch(id) {
  openModal({
    title: "彻底删除",
    body: '<p class="warn-text">这一批内容将被永久删除，<b>无法恢复</b>。确定继续吗？</p>',
    ok: "彻底删除",
    onOk: async () => {
      const { status, data } = await api(`/api/trash/${id}`, { method: "DELETE" });
      if (status !== 200) return show(data.error || "清理失败", false), false;
      await loadWorkspace();
      show("已永久删除", true);
    },
  });
}

function renderShares() {
  document.getElementById("shareRows").innerHTML = driveState.shares.map(share => `<div class="tr" data-id="${share.token}">
    <div class="file-cell"><span class="fic ${kindOf(share.name)}">${escapeHtml(share.name.split(".").pop().slice(0, 4).toUpperCase())}</span><span class="fname" style="cursor:default">${escapeHtml(share.name)}</span></div>
    <div class="link-cell"><span class="link-txt">${escapeHtml(share.url)}</span>${share.has_code ? '<span class="code-tag">有提取码</span>' : ""}</div>
    <span><span class="tag">${share.perm === "read" ? "只读" : "可编辑"}</span></span>
    <span><span class="tag ${share.valid ? "ok" : "off"}">${share.valid ? (formatTime(share.expire_at) === "—" ? "永久有效" : formatTime(share.expire_at)) : ({canceled:"已取消", expired:"已过期", deleted:"文件已删除"}[share.status] || "已失效")}</span></span>
    <span class="fsize">${share.visit_count} 次</span>
    <div class="acts"><button class="act act-ghost" data-sact="copy">复制</button><button class="act act-del" data-sact="cancel" ${share.status === "canceled" ? "disabled" : ""}>取消</button></div></div>`).join("");
  document.getElementById("shareEmpty").hidden = driveState.shares.length > 0;
  document.getElementById("shareNum").textContent = driveState.shares.length;
}

async function refreshShares({notify = true} = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) return;
  const request = ++sharesRequest;
  const button = document.getElementById("toSharesList");
  const status = document.getElementById("shareStatus");
  button.disabled = true;
  button.textContent = "刷新中…";
  status.textContent = "正在获取最新分享…";
  try {
    const result = await api("/api/shares", {cache:"no-store",signal:AbortSignal.timeout(10000)}, token);
    if (request !== sharesRequest || token !== localStorage.getItem(TOKEN_KEY)) return;
    if (result.status !== 200) throw new Error(result.data.error || "刷新失败，请重试");
    driveState.shares = result.data.shares;
    renderShares();
    status.textContent = `已更新 · ${new Date().toLocaleTimeString("zh-CN")} · 共 ${driveState.shares.length} 条分享`;
    if (notify) show("分享列表已刷新", true);
  } catch (error) {
    if (request === sharesRequest) status.textContent = error.message;
  } finally {
    if (token === localStorage.getItem(TOKEN_KEY)) { button.disabled = false; button.textContent = "刷新列表"; }
  }
}

function copyText(text) {
  const done = () => show("已复制到剪贴板", true);
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(done).catch(() => show("复制失败，请手动选择", false));
  else {
    const field = document.createElement("textarea");
    field.value = text;
    document.body.append(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    if (copied) done(); else show("请手动复制：" + text, true);
  }
}

function showShareSuccess(share, code) {
  const url = location.origin + share.url;
  openModal({
    title: "分享已创建",
    hideCancel: true,
    body: `<div class="ok-ico">✓</div><p class="ok-tip">「${escapeHtml(share.name)}」的分享链接已生成</p>
      <div class="copy-box"><input readonly value="${escapeHtml(url)}" id="shUrl"><button class="btn btn-primary sm" id="shCopy">复制</button></div>
      <div class="ok-meta">${code ? `提取码 <b>${escapeHtml(code)}</b> · ` : ""}${share.perm === "read" ? "只读" : "可编辑"} · 已加入「我的分享」</div>`,
    ok: "完成",
  });
  document.getElementById("shCopy").onclick = () => copyText(url + (code ? `  提取码：${code}` : ""));
}

function openShare(id) {
  const item = findDriveItem(id);
  if (!item) return;
  const code = Math.random().toString(36).slice(2, 6).toUpperCase();
  openModal({
    title: "创建分享链接",
    body: `<div class="share-file"><span class="fic ${kindOf(item.name)}">${escapeHtml(badgeText(item))}</span><span>${escapeHtml(item.name)}</span></div>
      <div class="field"><span class="field-label">有效期</span><div class="seg wide" id="shExp"><button data-v="1">1 天</button><button data-v="7" class="on">7 天</button><button data-v="30">30 天</button><button data-v="-1">永久</button></div></div>
      <div class="field"><span class="field-label">提取码</span><label class="check"><input type="checkbox" id="shNeed" checked> 需要提取码</label><div class="row"><input class="input" id="shCode" value="${code}" maxlength="6" style="text-transform:uppercase"></div></div>
      <div class="field"><span class="field-label">权限</span><div class="seg wide" id="shPerm"><button data-v="read" class="on">只读</button><button data-v="write">可编辑</button></div></div>
      <span class="field-hint">分享链接按所选有效期、提取码和权限生效</span>`,
    ok: "创建分享",
    onOk: async () => {
      const days = Number(document.querySelector("#shExp button.on")?.dataset.v || 7);
      const perm = document.querySelector("#shPerm button.on")?.dataset.v || "read";
      const needCode = document.getElementById("shNeed").checked;
      const shareCode = needCode ? document.getElementById("shCode").value.trim().toUpperCase() : "";
      if (needCode && !/^[A-Z0-9]{4,6}$/.test(shareCode)) return show("提取码需要 4-6 位字母或数字", false), false;
      const { status, data } = await api("/api/shares", {
        json: { node_id: item.id, expire_days: days, code: shareCode || null, perm },
      });
      if (status !== 201) return show(data.error || "创建分享失败", false), false;
      await loadWorkspace();
      showShareSuccess({ ...data, name: item.name, perm }, shareCode);
      return false;
    },
  });
  document.getElementById("modalBody").onclick = event => {
    const button = event.target.closest(".seg button");
    if (button) [...button.parentElement.children].forEach(child => child.classList.toggle("on", child === button));
  };
}

function inlineMd(value) {
  return escapeHtml(value).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, '<code class="ic">$1</code>');
}

function mdToHtml(markdown) {
  const out = [];
  let code = false, buffer = [], list = false;
  const closeList = () => { if (list) { out.push("</ul>"); list = false; } };
  for (const line of markdown.split("\n")) {
    if (/^\s*```/.test(line)) {
      if (code) { out.push(`<pre><code>${escapeHtml(buffer.join("\n"))}</code></pre>`); buffer = []; code = false; }
      else { closeList(); code = true; }
      continue;
    }
    if (code) { buffer.push(line); continue; }
    if (/^#{1,4}\s+/.test(line)) {
      closeList();
      const level = line.match(/^#+/)[0].length;
      out.push(`<h${level}>${inlineMd(line.replace(/^#{1,4}\s+/, ""))}</h${level}>`);
    } else if (/^>\s?/.test(line)) {
      closeList(); out.push(`<blockquote>${inlineMd(line.replace(/^>\s?/, ""))}</blockquote>`);
    } else if (/^[-*]\s+/.test(line)) {
      if (!list) { out.push("<ul>"); list = true; }
      out.push(`<li>${inlineMd(line.replace(/^[-*]\s+/, ""))}</li>`);
    } else if (/^\s*$/.test(line)) closeList();
    else { closeList(); out.push(`<p>${inlineMd(line)}</p>`); }
  }
  if (code) out.push(`<pre><code>${escapeHtml(buffer.join("\n"))}</code></pre>`);
  closeList();
  return out.join("");
}

function codeToHtml(code) {
  return `<div class="code-wrap">${code.split("\n").map((line, index) =>
    `<div class="ln"><i>${index + 1}</i><code>${escapeHtml(line)}</code></div>`).join("")}</div>`;
}

async function apiBlob(path, token, signal) {
  const response = await fetch(path, { signal, headers: { Authorization: `Bearer ${token}` } });
  if (response.status === 401 && token === localStorage.getItem(TOKEN_KEY)) { clearSession(); show("登录已失效，请重新登录", false); }
  return { status: response.status, data: response.status === 200 ? await response.blob() : await response.json().catch(() => ({})) };
}

function closePreview() {
  driveState.previewRequest?.controller.abort();
  document.getElementById("preview").classList.remove("on");
  document.getElementById("pvScrim").classList.remove("on");
  document.getElementById("preview").setAttribute("aria-hidden", "true");
  if (driveState.previewUrl) URL.revokeObjectURL(driveState.previewUrl);
  driveState.previewUrl = null;
  driveState.previewId = null;
  driveState.previewRequest = null;
}

async function openPreview(id, retry = false) {
  const item = findDriveItem(id);
  if (!item || item.type === "folder") return;
  closePreview();
  driveState.previewId = id;
  const request = driveState.previewRequest = {controller: new AbortController()};
  const kind = kindOf(item.name);
  const icon = document.getElementById("pvIco");
  icon.className = `fic ${kind}`;
  icon.textContent = badgeText(item);
  document.getElementById("pvName").textContent = item.name;
  document.getElementById("pvSub").textContent = `${item.type} · ${formatSize(item.size)} · ${formatTime(item.mtime)} 修改`;
  const body = document.getElementById("pvBody");
  body.innerHTML = '<div class="pv-unsupported"><p>正在读取文件…</p></div>';
  document.getElementById("preview").classList.add("on");
  document.getElementById("pvScrim").classList.add("on");
  document.getElementById("preview").setAttribute("aria-hidden", "false");
  const token = localStorage.getItem(TOKEN_KEY);
  const path = `/api/items/${id}/content`;
  try {
    let response;
    const deadline = Date.now() + 120000;
    let first = true;
    do {
      response = await apiBlob(path + (first && retry ? "?retry=1" : ""), token, request.controller.signal);
      first = false;
      if (driveState.previewRequest !== request || token !== localStorage.getItem(TOKEN_KEY)) return;
      if (response.status !== 202) break;
      if (Date.now() >= deadline) throw new Error("文档仍在转换中，请稍后重试，也可先下载查看");
      body.innerHTML = `<div class="pv-unsupported"><p>${response.data.status === "queued" ? "文档正在排队转换…" : "正在生成文档预览…"}</p></div>`;
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (driveState.previewRequest !== request) return;
    } while (true);
    const {status, data} = response;
    if (status !== 200) throw new Error(data.error || "预览失败，请重试");
    if (["img", "pdf"].includes(kind) || data.type.split(";")[0] === "application/pdf") {
      driveState.previewUrl = URL.createObjectURL(data);
      body.innerHTML = kind === "img"
        ? `<div class="img-demo"><img src="${driveState.previewUrl}" alt="${escapeHtml(item.name)}" style="width:100%;display:block"></div>`
        : `<iframe src="${driveState.previewUrl}" title="${escapeHtml(item.name)}" style="width:100%;height:100%;min-height:65vh;border:0;background:#fff"></iframe>`;
    } else {
      const text = await data.text();
      if (driveState.previewRequest !== request) return;
      body.innerHTML = kind === "md" ? `<div class="md">${mdToHtml(text)}</div>` : codeToHtml(text);
    }
  } catch (error) {
    if (driveState.previewRequest === request) body.innerHTML = `<div class="pv-unsupported"><b>${escapeHtml(item.name)}</b><p>${escapeHtml(error.message || "网络错误，请重试")}</p><button class="btn btn-ghost sm" id="previewRetry">重试</button></div>`;
    if (driveState.previewRequest === request) document.getElementById("previewRetry")?.addEventListener("click", () => openPreview(id, true));
  }
}

function goChat() {
  if (location.hash !== "#/chat") location.hash = "#/chat";
  else applyHash();
}

function goHome() {
  if (location.hash !== "#/home") location.hash = "#/home";
  else applyHash();
}

function applyHash() {
  const hash = location.hash || "#/home";
  const chat = hash.startsWith("#/chat");
  const trash = hash === "#/trash";
  const shares = hash === "#/shares";
  document.getElementById("view-drive").classList.toggle("is-active", !chat && !trash && !shares);
  document.getElementById("view-chat").classList.toggle("is-active", chat);
  document.getElementById("view-trash").classList.toggle("is-active", trash);
  document.getElementById("view-shares").classList.toggle("is-active", shares);
  document.getElementById("globalBack").hidden = !(chat || trash || shares);
  document.getElementById("brandSub").textContent = chat ? "AI 陪聊" : trash ? "回收站" : shares ? "我的分享" : "云存储";
  if (trash) renderTrash();
  if (shares) { renderShares(); refreshShares({notify:false}); }
  closePreview();
  closeDrawer();
  closeCtx();
}

function openDrawer() {
  document.getElementById("drawer").classList.add("on");
  document.getElementById("scrim").classList.add("on");
  document.getElementById("drawer").setAttribute("aria-hidden", "false");
}

function closeDrawer() {
  document.getElementById("drawer").classList.remove("on");
  document.getElementById("scrim").classList.remove("on");
  document.getElementById("drawer").setAttribute("aria-hidden", "true");
}

function autosizeAssistantQuestion() {
  assistant.question.style.height = "auto";
  assistant.question.style.height = `${Math.min(120, assistant.question.scrollHeight)}px`;
}

function usernameEl() { return document.getElementById("username"); }
function passwordEl() { return document.getElementById("password"); }

document.getElementById("logoutBtn").onclick = logout;
passwordEl().onkeydown = event => { if (event.key === "Enter") login(); };
document.getElementById("fabBtn").onclick = goChat;
document.getElementById("aiEntry").onclick = goChat;
document.getElementById("globalBack").onclick = goHome;
document.getElementById("openDrawerBtn").onclick = openDrawer;
document.getElementById("openDrawerBtn2").onclick = openDrawer;
assistant.modelFetch.onclick = fetchAssistantModels;
assistant.unlock.onclick = openAssistantAccess;
assistant.newConversation.onclick = newAssistantConversation;
assistant.deleteConversation.onclick = deleteAssistantConversation;
assistant.compact.onclick = compactAssistantConversation;
assistant.send.onclick = submitAssistantQuestion;
assistant.file.onchange = saveAssistantFileSelection;
assistant.model.onchange = () => {
  const model = assistant.model.value;
  updateAssistantControls();
  if (!activeConversation || !model) return;
  withConversation(async run => {
    try {
      await assistantData(`${CONVERSATIONS_API}/${activeConversation.id}/model`, run.token, {json:{model}});
      if (isCurrentAssistantRun(run)) activeConversation.model = model;
    } catch (error) {
      if (isCurrentAssistantRun(run)) assistant.model.value = activeConversation.model || "";
      throw error;
    }
  });
};
assistant.webSearch.onchange = updateAssistantControls;
assistant.cancel.onclick = cancelAssistantAnalysis;
assistant.prompts.onclick = event => {
  const button = event.target.closest("button[data-prompt]");
  if (button) askAssistant(button.dataset.prompt, button.dataset.analysis);
};
document.getElementById("uploadBtn").onclick = upload;
document.getElementById("clearChatBtn").onclick = clearAssistantConversation;
document.getElementById("drawerClose").onclick = closeDrawer;
document.getElementById("scrim").onclick = closeDrawer;
document.getElementById("clearAttach").onclick = () => {
  assistant.file.value = "";
  saveAssistantFileSelection();
};
document.addEventListener("keydown", event => {
  if (event.key === "Escape") closeDrawer();
});
window.addEventListener("hashchange", applyHash);

document.querySelectorAll(".nav-link").forEach(button => {
  button.onclick = () => { location.hash = button.dataset.nav === "trash" ? "#/trash" : "#/shares"; };
});
document.getElementById("tree").onclick = event => {
  const caret = event.target.closest("[data-caret]");
  if (caret) {
    const id = caret.dataset.caret;
    if (driveState.expanded.has(id)) driveState.expanded.delete(id);
    else driveState.expanded.add(id);
    renderTree();
    return;
  }
  const enter = event.target.closest("[data-enter]");
  if (enter) navTo(enter.dataset.enter);
};
document.getElementById("crumbs").onclick = event => {
  const button = event.target.closest(".crumb");
  if (button) navTo(button.dataset.id);
};
document.getElementById("qInput").oninput = event => {
  driveState.q = event.target.value;
  clearTimeout(event.target.searchTimer);
  event.target.searchTimer = setTimeout(() => loadWorkspace({itemsOnly:true}), 250);
};
document.getElementById("clearQ").onclick = () => {
  driveState.q = "";
  document.getElementById("qInput").value = "";
  loadWorkspace();
};
document.getElementById("typeSel").onchange = event => { driveState.type = event.target.value; loadWorkspace({itemsOnly:true}); };
document.getElementById("sortSel").onchange = event => { driveState.sortKey = event.target.value; loadWorkspace({itemsOnly:true}); };
document.getElementById("sortDirBtn").onclick = () => {
  driveState.sortDir = driveState.sortDir === "desc" ? "asc" : "desc";
  document.getElementById("sortDirBtn").textContent = driveState.sortDir === "desc" ? "↓" : "↑";
  loadWorkspace({itemsOnly:true});
};
document.getElementById("viewSeg").onclick = event => {
  const button = event.target.closest("button[data-v]");
  if (!button) return;
  driveState.mode = button.dataset.v;
  document.querySelectorAll("#viewSeg button").forEach(item => item.classList.toggle("on", item === button));
  renderFiles();
};
document.getElementById("uploadTarget").onchange = event => { driveState.uploadTo = event.target.value; };
document.getElementById("newFolderBtn").onclick = openNewFolder;

async function openDriveItem(id) {
  const item = findDriveItem(id);
  if (!item) return;
  if (driveState.q && item.type === "file") {
    driveState.highlightId = id;
    await navTo(item.parent_id || "root");
    driveState.q = "";
    document.getElementById("qInput").value = "";
    return;
  }
  if (item.type === "folder") await navTo(id);
  else await openPreview(id);
}

document.addEventListener("click", event => {
  const open = event.target.closest("[data-open]");
  if (open) return void openDriveItem(open.dataset.open);
  const action = event.target.closest("[data-act]");
  if (action) {
    const row = action.closest("[data-id]");
    const id = row?.dataset.id;
    if (!id) return;
    const item = findDriveItem(id);
    if (action.dataset.act === "open") openDriveItem(id);
    if (action.dataset.act === "preview") openPreview(id);
    if (action.dataset.act === "ask" && item?.type === "file") focusAssistant(Number(numericId(id)));
    if (action.dataset.act === "share") openShare(id);
    if (action.dataset.act === "more") openCtx(action, id);
    return;
  }
  if (!event.target.closest("#ctxMenu") && !event.target.closest('[data-act="more"]')) closeCtx();
});
document.getElementById("ctxMenu").onclick = event => {
  const button = event.target.closest("[data-c]");
  if (!button) return;
  const id = document.getElementById("ctxMenu").dataset.id;
  const item = findDriveItem(id);
  closeCtx();
  if (button.dataset.c === "download" && item) download(Number(numericId(id)), item.name);
  if (button.dataset.c === "rename") openRename(id);
  if (button.dataset.c === "move") openMove(id);
  if (button.dataset.c === "share") openShare(id);
  if (button.dataset.c === "delete") confirmDelete(id);
};
window.addEventListener("scroll", closeCtx, true);

document.getElementById("modalCancel").onclick = closeModal;
document.getElementById("modalX").onclick = closeModal;
document.getElementById("modalScrim").onclick = closeModal;
document.getElementById("trashRows").onclick = event => {
  const button = event.target.closest("[data-tact]");
  if (!button) return;
  const id = button.closest(".tr").dataset.id;
  if (button.dataset.tact === "restore") restoreBatch(id);
  if (button.dataset.tact === "purge") purgeBatch(id);
};
document.getElementById("emptyTrashBtn").onclick = () => {
  if (!driveState.trash.length) return show("回收站已经是空的", true);
  openModal({
    title: "清空回收站",
    body: `<p class="warn-text">回收站中的 ${driveState.trash.length} 批内容将被永久删除，无法恢复。确定清空吗？</p>`,
    ok: "清空",
    onOk: async () => {
      const { status, data } = await api("/api/trash", { method: "DELETE" });
      if (status !== 200) return show(data.error || "清空失败", false), false;
      await loadWorkspace();
      show("回收站已清空", true);
    },
  });
};
document.getElementById("shareRows").onclick = event => {
  const button = event.target.closest("[data-sact]");
  if (!button) return;
  const token = button.closest(".tr").dataset.id;
  const share = driveState.shares.find(item => item.token === token);
  if (!share) return;
  if (button.dataset.sact === "copy") copyText(location.origin + share.url);
  if (button.dataset.sact === "cancel") {
    openModal({
      title: "取消分享",
      body: `<p class="warn-text">取消后「${escapeHtml(share.name)}」的链接立即失效。确定取消吗？</p>`,
      ok: "取消分享",
      onOk: async () => {
        const { status, data } = await api(`/api/shares/${token}`, { method: "DELETE" });
        if (status !== 200) return show(data.error || "取消失败", false), false;
        await loadWorkspace();
        show("分享已取消", true);
      },
    });
  }
};
document.getElementById("toSharesList").onclick = () => refreshShares();
document.getElementById("pvClose").onclick = closePreview;
document.getElementById("pvScrim").onclick = closePreview;
document.getElementById("pvDownload").onclick = () => {
  const item = findDriveItem(driveState.previewId);
  if (item) download(Number(numericId(item.id)), item.name);
};
document.getElementById("pvAsk").onclick = () => {
  const id = driveState.previewId;
  closePreview();
  focusAssistant(Number(numericId(id)));
};
document.getElementById("pvShare").onclick = () => openShare(driveState.previewId);
document.getElementById("pvRename").onclick = () => openRename(driveState.previewId);
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    closePreview();
    closeModal();
    closeCtx();
  }
});

const fileInput = document.getElementById("fileInput");
document.getElementById("pickBtn").onclick = () => fileInput.click();
fileInput.addEventListener("change", syncUploadSelection);
const dropZone = document.getElementById("dropZone");
for (const type of ["dragenter", "dragover"]) {
  dropZone.addEventListener(type, event => {
    event.preventDefault();
    dropZone.classList.add("drag");
  });
}
for (const type of ["dragleave", "drop"]) {
  dropZone.addEventListener(type, event => {
    event.preventDefault();
    dropZone.classList.remove("drag");
  });
}
dropZone.addEventListener("drop", event => {
  if (uploading || !event.dataTransfer.files.length) return;
  fileInput.files = event.dataTransfer.files;
  syncUploadSelection();
});

assistant.question.addEventListener("input", autosizeAssistantQuestion);
assistant.question.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    submitAssistantQuestion(event);
  }
});
syncUploadSelection();
applyHash();

// 已有 token 直接进面板
if (localStorage.getItem(TOKEN_KEY)) enterPanel();
