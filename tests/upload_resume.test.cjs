const assert = require("node:assert/strict");
const { webcrypto } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const test = require("node:test");
const { runInNewContext } = require("node:vm");

const source = readFileSync(join(__dirname, "../web/app.js"), "utf8");
const chunkSize = 4 * 1024 * 1024;
const file = new File([Buffer.alloc(2 * chunkSize + 1)], "large.bin");

function openPage(storage, handle, id = 7) {
  const input = { files: [file] };
  const msg = {};
  const context = {
    crypto: webcrypto,
    fileInput: input,
    currentUserId: id,
    show: text => { msg.textContent = text; },
    clearSession: () => {},
    clearTimeout: () => {},
    document: { getElementById: key => key === "fileInput" ? input : msg },
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    fetch: async (url, options) => {
      const [status, data] = await handle(url, options);
      return new Response(JSON.stringify(data), { status });
    },
    setTimeout: callback => callback(),
  };
  const tested = source.slice(source.indexOf("async function api("), source.indexOf("async function login("))
    + source.slice(source.indexOf("async function uploadOne("), source.indexOf("async function download("));
  context.TOKEN_KEY = "tinydrive_token";
  runInNewContext(tested, context);
  return { input, msg, upload: (parent = 0) => context.uploadOne(input.files[0], parent) };
}

test("reopening the page resumes the existing upload and sends only missing chunks", async () => {
  const storage = new Map();
  let rejectChunks = true;
  let progressStatus = 401;
  let creates = 0;
  const uploads = [];
  const handle = async (url, options) => {
    if (url === "/api/files/check") return [200, { instant: false }];
    if (url === "/api/uploads") return [201, { id: ++creates }];
    if (url === "/api/uploads/1") {
      return [progressStatus, {
        filename: file.name, total_size: file.size, total_chunks: 3, parent_id: 0, chunks: [0],
      }];
    }
    if (url === "/api/uploads/1/chunks/1" && rejectChunks) throw new Error("offline");
    if (url.startsWith("/api/uploads/1/chunks/")) {
      uploads.push([url.at(-1), options.body.size]);
      return [201, {}];
    }
    assert.equal(url, "/api/uploads/1/complete");
    return [201, { id: 99 }];
  };

  const first = openPage(storage, handle);
  await first.upload();
  assert.match(first.msg.textContent, /可继续此任务/);
  assert.deepEqual(uploads, [["0", chunkSize]]);
  assert.equal(storage.size, 1);

  const reopened = openPage(storage, handle);
  await reopened.upload();
  assert.match(reopened.msg.textContent, /重新登录/);
  assert.equal(storage.size, 1);

  rejectChunks = false;
  progressStatus = 200;
  assert.equal(await reopened.upload(), true);
  assert.match(reopened.msg.textContent, /已上传/);
  assert.equal(creates, 1);
  assert.deepEqual(uploads, [["0", chunkSize], ["1", chunkSize], ["2", 1]]);
  assert.equal(storage.size, 0);
});

test("an account or content change does not reuse the recorded upload", async () => {
  const storage = new Map();
  let creates = 0;
  const handle = (url) => {
    if (url === "/api/files/check") return [200, { instant: false }];
    if (url === "/api/uploads") return [201, { id: ++creates }];
    assert.equal(url, `/api/uploads/${creates}/chunks/0`);
    return [400, { error: "上传中断" }];
  };

  await openPage(storage, handle).upload();
  await openPage(storage, handle, 8).upload();
  const changed = openPage(storage, handle);
  changed.input.files = [new File(["a", file.slice(1)], file.name)];
  await changed.upload();
  assert.equal(creates, 3);
  assert.equal(storage.size, 3);
});

test("a missing server-side task is replaced after the browser reloads", async () => {
  const storage = new Map();
  let creates = 0;
  let lookedUp = false;
  const handle = (url) => {
    if (url === "/api/files/check") return [200, { instant: false }];
    if (url === "/api/uploads") return [201, { id: ++creates }];
    if (url === "/api/uploads/1") {
      lookedUp = true;
      return [404, {}];
    }
    assert.equal(url, `/api/uploads/${creates}/chunks/0`);
    return [400, { error: "上传中断" }];
  };

  await openPage(storage, handle).upload();
  assert.deepEqual([...storage.values()], ["1"]);
  await openPage(storage, handle).upload();
  assert.equal(lookedUp, true);
  assert.deepEqual([...storage.values()], ["2"]);
});

 test("the destination is part of the resume identity", async () => {
  const storage = new Map();
  let creates = 0;
  const page = openPage(storage, url => {
    if (url === "/api/files/check") return [200, {instant:false}];
    if (url === "/api/uploads") return [201, {id:++creates}];
    return [400, {error:"上传中断"}];
  });
  await page.upload();
  assert.equal(storage.size, 1);
  const before = [...storage.keys()][0];
  assert.match(before, /\[7,0,/);
  await page.upload(19);
  assert.equal(creates, 2);
  assert.equal(storage.size, 2);
  assert.match([...storage.keys()][1], /\[7,19,/);
});
