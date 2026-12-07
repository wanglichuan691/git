# TinyDrive 交接说明（前端设计稿 → C++ 后端落地）

> 给接手人的一句话：**`TinyDrive云盘-完整版.html` 是 UI 与交互的唯一基准，不是"参考图"。**
> 你的任务是让它接上真实后端并把交互坐实，不是重新设计界面。

---

## 0. 现状与边界

| 项目 | 现状 |
|---|---|
| 前端 | 单文件 HTML，零依赖，纯前端可跑；所有数据在内存 `state` 里（`items / trash / shares / chats`） |
| 后端 | 无。上传、删除、分享、AI 回答全部是本地模拟 |
| 已实现交互 | 目录树折叠、进入目录、上传到指定分类、列表/网格视图、搜索、筛选排序、预览抽屉、回收站、分享配置 |
| 要做的事 | ① 用 C++ 写后端并落库落盘；② 把前端 `state` 的写操作替换成 API 调用；③ **不改变现有信息层级与视觉** |

**不允许改的**：整体布局（全屏侧栏 + 右侧主区 + 右侧预览抽屉）、五个功能模块的位置、AI 客服独立页与齿轮配置抽屉、中文文案风格。
**允许改的**：新增接口、加 loading/错误态、把"假 toast"换成真实反馈。

---

## 1. 数据模型

```
node
  id          string(uuid)      唯一
  parent_id   string | null     null = 根
  kind        folder | file
  name        string           同层唯一
  size        int64            folder = 递归求和（服务端算，不给前端算）
  mime        string
  storage_key string | null    仅 file，内容寻址
  created_at / updated_at  int64(ms)
  deleted_at  int64 | null     软删；null = 未删
  delete_batch string | null   一次删除动作产生一个批次，回收站按批次整树恢复
```

```
share
  id, node_id, token(短链), code_hash(提取码, 4-6位, 存 hash 不存明文),
  perm(read | write), expire_at(int64|null = 永久), created_at, visit_count
```

规则：
- 删除 = 打 `deleted_at` + `delete_batch`，**不物理删文件**；30 天后定时任务清理。
- 恢复：按 `delete_batch` 恢复整棵子树；若父节点已不在，恢复到根。
- 同层重名：`409`，前端给"重命名/覆盖"选项，不自动改名。

---

## 2. HTTP 接口契约

统一前缀 `/api`，返回 `{ "ok": true, "data": ... }`，失败 `{ "ok": false, "code": "...", "message": "..." }`。
错误码：`UNAUTHORIZED 401 / FORBIDDEN 403 / NOT_FOUND 404 / CONFLICT 409 / TOO_LARGE 413 / RATE_LIMIT 429`。

### 目录与列表

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tree` | 只返 folder 的树 + 每个节点的 `count`（直接子项数）。**树里不出现文件**，与设计稿一致 |
| GET | `/api/items?parent=&q=&type=&sort=name|mtime|size&order=asc|desc` | 当前目录列表；`q` 非空时**全盘搜索**，每项必须带 `path`（面包屑字符串） |
| POST | `/api/folders` | `{name, parent_id}` 新建分类，返回新节点 |
| PATCH | `/api/items/:id` | `{name?, parent_id?}` 重命名 / 移动；移动要防环（目标不能是自己的子孙） |

### 文件

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/upload` | multipart，字段 `parent_id` + `file`；单文件 ≤ 200 MB，**流式落盘**，不整包读内存 |
| GET | `/api/items/:id/content` | 预览：`text/*` 原样返回；`application/pdf` 支持 Range；docx/xlsx 返回转换后的 PDF 或 415 |
| GET | `/api/items/:id/download` | 附件下载，`Content-Disposition` 带原文件名 |
| GET | `/api/quota` | `{used, total}`，前端侧栏底部容量条读这个 |

### 回收站

| 方法 | 路径 | 说明 |
|---|---|---|
| DELETE | `/api/items/:id` | 软删整棵子树，返回 `batch_id` |
| GET | `/api/trash` | `{batch_id, root_name, item_count, size, deleted_at, expire_at}` 列表 |
| POST | `/api/trash/:batch/restore` | 整批恢复 |
| DELETE | `/api/trash/:batch` | 彻底删除（物理删 blob，需引用计数） |
| DELETE | `/api/trash` | 清空 |

### 分享

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/shares` | `{node_id, expire_days|null, code|null, perm}`，返回 `link, token` |
| GET | `/api/shares` | 我的分享，带 `visit_count`、剩余有效期、状态（有效/已过期/已取消） |
| DELETE | `/api/shares/:id` | 取消分享（立即 404 化） |
| GET | `/s/:token?code=` | **公开提取页**，不走鉴权；校验提取码 → 校验有效期 → 按 `perm` 决定是否允许写 |

### AI 客服（可放到 P2）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/chat` | SSE 流式；入参 `{conversation_id, model, file_id?, messages}`；`file_id` 存在时后端按需切片检索该文件 |
| GET/POST | `/api/conversations` | 会话列表 / 新建 / 删除；上下文占用（已用 token / 上限）由后端回传 |

---

## 3. 交互契约（最容易做错的地方）

1. **折叠是前端状态，不是接口字段。** `expanded` 只存在前端；`GET /api/tree` 每次返全量树即可，节点量 < 2000 无需分页。
2. **点三角 ≠ 进目录。** 三角只展开；点名称才 `GET /api/items?parent=` 并改面包屑。
3. **进入深层目录要自动展开祖先链**（`ensureExpanded`），返回值里给了 `path` 就按 path 展开，别让树处于"高亮了但看不见"的状态。
4. **上传目标独立于当前目录。** 上传条的下拉是显式落点，默认跟随当前目录，用户改了下拉就按下拉走 —— 这是"文件归入分类"的核心，别简化成"永远传到当前目录"。
5. **搜索穿透目录。** 结果必须显示路径，点击结果跳到其父目录并高亮该文件。
6. **排序/筛选能在服务端做就在服务端做**，前端只传参；文件夹永远排在最前。
7. **删除不立即消失**，走回收站并显示"剩余 30 天"。
8. **分享成功后展示真实链接与提取码**，前端要能复制；"我的分享"里取消后立即失效。

---

## 4. C++ 后端建议（最小可行）

- **框架**：起步用 `cpp-httplib`（单头文件、同步够用）；要并发/长连接再换 **Drogon**。别一上来上 Boost.Beast，样板代码会压掉进度。
- **元数据**：SQLite3（WAL 模式），单文件 `tiny.db`；表 `nodes / shares / sessions`，全部走参数化 SQL。
- **文件内容**：内容寻址 `blobs/ab/cd/<sha256>`，DB 存 `storage_key`；引用计数 + 定时 GC，天然去重。
- **上传**：`Content-Length` 先校验 ≤ 200 MB → 流式写 `*.part` → 校验 sha256 → 原子 `rename` 入库；失败清理残片。
- **安全**：路径只从 DB 拼，永远不接受前端传路径；`realpath` 二次校验防穿越；MIME 白名单；文件名落库前做 UTF-8 与非法字符处理；提取码比较用常量时间。
- **预览**：md / 代码后端只给原文（前端已有渲染与高亮）；PDF 直出 + Range；docx/xlsx 用 `libreoffice --headless` 转 PDF 并缓存到 `cache/`，超时降级为"仅下载"。
- **性能**：`/api/items` 单查询带 `parent_id` 索引；树接口一条 `WITH RECURSIVE` 或内存树缓存 + 写操作失效。

分层建议：`main.cpp`（路由）→ `service/`（node、upload、trash、share）→ `store/`（SQLite DAO）→ `blob/`（内容寻址）。别把 SQL 写进 handler。

---

## 5. 前端要改的地方（清单）

- `state.items / trash / shares` 保留为**展示缓存**，写操作全部改成 `fetch`，成功后局部刷新（别整页重渲）。
- 替换点：`renderItems` 取数、`uploadFiles`、`doDelete`、`restoreBatch`、`purgeBatch`、`openShare/confirmShare`、`renderShares`、`quota`。
- 新增：`api.js` 薄封装（统一 `ok/code/message` 处理）、列表 loading 骨架、失败重试 toast、401 跳登录。
- 保持：`navTo / toggleFolder / renderTree` 的逻辑不动，只把数据源换成接口返回。

---

## 6. 验收清单（逐条过）

- [ ] 冷启动：树只展开根，文件不出现于树中
- [ ] 点三角：只展开，目录不变、面包屑不变
- [ ] 点名称：进入目录，祖先自动展开，当前节点高亮，上传下拉自动跟随
- [ ] 上传到「设计稿」而当前在「全部文件」：文件确实落在设计稿，树计数 +1
- [ ] 新建文件夹后立刻出现在树里，空文件夹无三角
- [ ] 搜索「会议」：命中跨目录文件并显示路径，点击可跳转定位
- [ ] 排序 size 降序：文件夹仍在前，数字正确（不按字符串排）
- [ ] 删除文件夹：整棵子树进回收站，占一个批次，可整批恢复
- [ ] 回收站倒计时 30 天，彻底删除后 blob 被 GC
- [ ] 分享：设 7 天 + 提取码 + 只读，公开链接输错码被拒，权限生效，取消后失效
- [ ] 200 MB 边界：199 MB 通过，201 MB 返回 413 且不留残片
- [ ] 越权：A 用户访问 B 的 node_id 返回 404（不是 403，避免探测）
- [ ] 断网/接口 500：前端有错误态，不白屏、不静默失败

---

## 7. 可直接发给对方的话（复制即用）

```
附件 TinyDrive云盘-完整版.html 是这个产品的 UI 与交互基准，请当"设计稿=验收标准"对待，
不要重画界面、不要改布局层级、不要换文案风格。

任务：为它实现 C++ 后端（建议 cpp-httplib 或 Drogon + SQLite3 + 内容寻址文件存储），
并把前端内存里的 mock 数据替换成真实 API 调用。接口契约、数据模型、交互规则、
禁止项、验收清单见附件《TinyDrive-交接说明.md》第 1-6 节，请严格按其中的字段名与语义实现。

硬性约束：
1. 目录树的折叠状态只在前端；接口返全量 folder 树（含 count），文件不进树。
2. 点三角只展开、点名称才进入；进入深层目录要自动展开祖先并高亮。
3. 上传区的"上传到"下拉是显式落点，必须支持把文件归入任意分类。
4. 删除一律软删进回收站（30 天，按批次整树恢复），不得物理直删。
5. 分享必须真实可配置：有效期、提取码、权限，且能取消。
6. 后端不接受前端传路径，只接受 node_id；所有 SQL 参数化；单文件上限 200 MB 流式落盘。

交付方式：先给 P0（登录占位 + 目录树 + 上传/下载 + 列表/搜索/排序）可跑通的最小版本，
再补 P1（预览 + 回收站）、P2（分享 + AI 客服）。每阶段附上验收清单的勾选结果，
接口有任何字段变更先同步我，不要私自改契约。
```

> （注：部分内容由豆包 AI 生成）