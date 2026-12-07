"use strict";
const base = location.pathname.replace(/\/$/, "");
const el = id => document.getElementById(id);
let code = new URLSearchParams(location.search).get("code") || "";
let editing = null;
let busy = false;
const url = suffix => `${base}${suffix}?code=${encodeURIComponent(code)}`;
const textFile = name => /\.(?:txt|md|markdown|json|csv|log|[cm]?js|ts|tsx|py|java|go|sh|css|html?|sql|ya?ml|xml|cpp|hpp?|c)$/i.test(name);
async function request(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw Object.assign(new Error(data.error || "操作失败，请稍后重试"), {status:response.status});
  }
  return response;
}
function report(error) { el("status").textContent = error.message || "网络连接失败，请重试"; }
async function action(run) {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button").forEach(button => {button.disabled = true;});
  el("status").textContent = "正在处理…";
  try { await run(); }
  catch (error) { report(error); }
  finally {
    busy = false;
    document.querySelectorAll("button").forEach(button => {button.disabled = false;});
  }
}
async function load() {
  el("files").replaceChildren();
  el("upload").hidden = true;
  el("editor").hidden = true;
  try {
    const data = await (await request(url("/info"))).json();
    el("unlock").hidden = true;
    el("status").textContent = "";
    el("title").textContent = data.name;
    el("details").textContent = `${data.perm === "write" ? "可编辑" : "只读"} · ${data.expire_at ? `有效期至 ${new Date(data.expire_at).toLocaleString("zh-CN")}` : "永久有效"} · ${data.files.length} 个文件`;
    for (const file of data.files) {
      const row = document.createElement("div"); row.className = "file";
      const name = document.createElement("span"); name.className = "name"; name.textContent = file.name;
      const size = document.createElement("span"); size.className = "meta"; size.textContent = `${file.size.toLocaleString()} B`; name.append(size);
      const controls = document.createElement("div"); controls.className = "actions";
      const download = document.createElement("a"); download.textContent = "下载"; download.href = url(`/${file.id}`); download.download = file.name; controls.append(download);
      if (data.perm === "write") {
        if (textFile(file.name) && file.size <= 512 * 1024) {
          const edit = document.createElement("button"); edit.textContent = "编辑文本";
          edit.onclick = () => action(async () => {
            const content = await (await request(url(`/${file.id}`))).text();
            editing = file; el("text").value = content; el("editorTitle").textContent = file.name;
            el("editor").hidden = false; el("status").textContent = ""; el("text").focus();
          }); controls.append(edit);
        }
        const replace = document.createElement("button"); replace.textContent = "替换内容";
        const input = document.createElement("input"); input.type = "file"; input.hidden = true;
        replace.onclick = () => input.click();
        input.onchange = () => action(async () => {
          const replacement = input.files[0]; if (!replacement) return;
          if (replacement.size > 200 * 1024 * 1024) throw new Error("单文件上限 200 MB");
          if (!confirm(`替换「${file.name}」的内容？文件名保持不变。`)) {el("status").textContent = ""; return;}
          await request(url(`/${file.id}`), {method:"PUT",body:replacement});
          await load(); el("status").textContent = "文件内容已更新";
        }); controls.append(replace,input);
      }
      row.append(name,controls); el("files").append(row);
    }
    if (!data.files.length) el("files").textContent = "此文件夹还没有文件";
    el("upload").hidden = !(data.folder && data.perm === "write");
  } catch (error) {
    if (error.status === 403) {
      el("unlock").hidden = false; el("details").textContent = "此分享需要提取码"; el("code").focus();
    } else el("details").textContent = "暂时无法读取分享";
    report(error);
  }
}
el("unlock").onsubmit = event => {event.preventDefault(); code=el("code").value.trim(); action(load);};
el("upload").onsubmit = event => {
  event.preventDefault(); action(async () => {
    const file = el("newFile").files[0]; if (!file) return;
    if (file.size > 200 * 1024 * 1024) throw new Error("单文件上限 200 MB");
    await request(`${url("/files")}&name=${encodeURIComponent(file.name)}`, {method:"POST",body:file});
    el("newFile").value = ""; await load(); el("status").textContent = "文件已上传";
  });
};
el("save").onclick = () => action(async () => {
  if (!editing) return;
  const content = new Blob([el("text").value], {type:"text/plain;charset=utf-8"});
  if (content.size > 512 * 1024) throw new Error("在线编辑支持 512 KiB 以内的文本");
  await request(url(`/${editing.id}`), {method:"PUT",body:content});
  await load(); el("status").textContent = "修改已保存";
});
el("closeEditor").onclick = () => {el("editor").hidden=true; editing=null;};
action(load);
