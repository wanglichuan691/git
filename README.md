# TinyDrive

基于 C++17、epoll 和线程池的高并发个人云存储服务。

本项目以经典开源项目 TinyWebServer 为起点进行全面重构与扩展：旧代码（`http_conn` 单体类、pthread 手搓封装、O(n) 链表定时器等）已全部移除，历史版本见 Git 记录。

## 特性

- **并发模型**：epoll ET + 非阻塞 I/O + EPOLLONESHOT + 线程池的 Reactor 模型，支持 Keep-Alive、连接空闲超时与优雅关闭（SIGTERM/SIGINT）
- **HTTP 层**：增量解析器（正确处理半包/粘包/pipeline）、REST 路由（`{id}` 路径参数、405+Allow）、中间件链
- **业务闭环**：注册登录、内存 Session、盐化 SHA-256 密码哈希、参数化 SQL（mysql_stmt）、文件上传/下载/删除/列表/分享链接（过期 410）
- **大文件**：流式上传（body 直写磁盘，内存占用与文件大小无关）、sendfile 零拷贝下载、HTTP Range 断点续传
- **分片与去重**：分片上传 + 断点续传、SHA-256 内容寻址秒传/去重（引用计数 + 条件删除防并发竞态）
- **云盘工作区**：多级目录、搜索与筛选、批次回收站、带提取码和读写权限的公开分享
- **文档预览**：文本、Markdown、图片、PDF；Office/OpenDocument 经 LibreOffice 异步转 PDF，按内容哈希缓存，保留原件下载
- **过载保护**：每用户令牌桶限流（429）+ 线程池有界队列背压（503）
- **AI 分析**：C++ 管文件与权限，Python 服务做内容理解——异步任务、摘要/关键词/分类建议、用户确认后才写标签、按 (SHA-256, 任务类型, 模型版本) 缓存复用结果
- **工程化**：Docker Compose 一键部署、ctest 单元/回归测试、`/metrics` Prometheus 风格监控

## 架构

```text
浏览器
  ↓
C++ Server（epoll ET + 线程池）
  ├── 认证 / 权限 / 文件存储 / MySQL
  ├── FileService（SHA-256 去重）/ UploadService（分片续传）
  └── AI 任务 API ──── 内部 HTTP（X-Service-Token）────┐
                                                      ↓
                                    Python AI Service（FastAPI）
                                      ├── 文本提取（txt/md/html/pdf）
                                      ├── 摘要 / 关键词 / 分类（本地引擎，
                                      │   接口与大模型一致，可插拔替换）
                                      └── 处理完回调 C++ 落库
```

```text
EventLoop (epoll ET, EPOLLONESHOT)
├── Acceptor          # ET 循环 accept 到 EAGAIN
├── Connection        # 发送队列保序、sendfile、流式上传 spool、背压 503
├── TimerManager      # std::set  O(log n)，供 epoll_wait 超时，无 SIGALRM
└── ThreadPool        # 有界队列（满则拒绝 → 背压）
      └── HttpServer
          ├── HttpParser      # 增量解析，on_headers 钩子 + body sink
          ├── Router          # 路径参数 + 中间件
          ├── AuthService     # Session / 密码哈希
          ├── FileService     # SHA-256 去重、引用计数
          ├── UploadService   # 分片上传与合并
          └── Repository      # MySQL 连接池（mysql_stmt 参数化、断线重建）
```

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
(cd build && ctest --output-on-failure)
```

浏览器续传逻辑的回归测试可用 Node.js 20+ 运行 `node --test tests/upload_resume.test.cjs`。

前后端联调、公开分享权限和浏览器验收说明见 [前端功能验收](docs/frontend-integration.md)。

### 面试动手实验

在 Linux 上安装 MySQL 8（`mysqld`、`mysql`）和 `strace`，构建后运行 `python3 tests/interview_lab.py`。脚本会在每个现象出现前暂停，让你先预测，再对照真实的系统调用和 SQL 记录。可用 `network`、`storage` 或 `complete` 参数单独运行一组，用 `--batch` 跳过暂停。数据库和上传文件都在临时目录，退出时清理。

## 运行（本机）

```bash
mysql -u<用户> -p <库名> < sql/001_init.sql   # 依次执行 001~009
./build/tinydrive -p 9000 -t 4 \
    -dh 127.0.0.1 -du <用户> -dw <密码> -dd <库名> \
    -sd /data/files -w ./web -l /data/log
```

## Docker Compose（一键部署）

应用以静态链接二进制运行在 `FROM scratch` 镜像中（约 20MB，离线可构建）：

```bash
cmake -S . -B build-static -DTINYDRIVE_STATIC=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-static -j
docker compose up -d        # http://localhost:9000
```

三个服务（MySQL、C++ 应用、Python AI）共享同一网络命名空间，全部经 127.0.0.1 内部互通，仅 9000 端口对外。上传文件和应用日志保存在项目的 `data/` 目录，AI 服务以只读方式挂载该目录。MySQL 数据保存在 `mysql_data` 卷，首次启动自动执行 `sql/` 下全部迁移。

## API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/register` / `/api/login` / `/api/logout` | 认证 |
| GET | `/api/me` | 当前用户与配额 |
| POST | `/api/files?name=` | 上传（流式落盘） |
| POST | `/api/files/check` | 秒传探测（SHA-256） |
| GET/DELETE | `/api/files/{id}` | 下载（支持 Range）/ 删除 |
| GET | `/api/files` | 列表 |
| POST | `/api/files/{id}/share` | 创建分享链接 |
| GET | `/s/{token}` | 公开提取页（支持提取码、文件夹浏览和下载） |
| POST | `/api/uploads` | 创建分片上传任务 |
| PUT | `/api/uploads/{id}/chunks/{n}` | 传分片（≤16MB，幂等） |
| GET | `/api/uploads/{id}` | 查进度（断点续传依据） |
| POST | `/api/uploads/{id}/complete` | 合并落库 |
| DELETE | `/api/uploads/{id}` | 放弃任务 |
| POST | `/api/ai/tasks` | 创建 AI 分析任务（异步，返回 task_id；全部命中缓存时直接返回结果） |
| GET | `/api/ai/tasks/{id}` | 轮询任务状态（含 `progress` 百分比）与结果 |
| POST | `/api/ai/tasks/{id}/cancel` | 取消任务（终态返回 409，迟到回调不会覆盖 canceled） |
| GET | `/api/files/{id}/ai` | 文件的 AI 结果与标签 |
| POST | `/api/files/{id}/tags/confirm` | 确认 AI 建议标签（用户确认才生效） |
| POST | `/internal/ai/results` | Python 回调（内部密钥校验） |
| GET | `/metrics` | Prometheus 文本指标 |

工作区接口与页面验收记录见 [前后端联调验收](docs/frontend-integration.md)。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/tree`、`/api/items` | 目录树、列表与全盘搜索/筛选/排序 |
| POST | `/api/folders` | 新建文件夹 |
| PATCH/DELETE | `/api/items/{id}` | 重命名/移动、软删除整树 |
| GET | `/api/items/{id}/content` | 真实内容预览，Office 转换中返回 202 |
| GET | `/api/quota`、`/api/trash` | 容量和批次回收站 |
| POST | `/api/trash/{batch}/restore` | 恢复整批文件 |
| DELETE | `/api/trash/{batch}`、`/api/trash` | 彻底删除、清空 |
| GET/POST | `/api/shares` | 管理或创建分享 |
| DELETE | `/api/shares/{id}` | 取消分享，公开访问立即失效 |

### Office 文档预览

Compose 的 AI 镜像包含 LibreOffice 和中文字体，支持 `doc/docx/xls/xlsx/ppt/pptx/odt/ods/odp/rtf`。首次打开时后台转换，页面显示排队或转换进度，完成后在原预览抽屉显示 PDF；下载按钮始终下载原文件。

单份 Office 文档最多 50 MiB，单次转换限时 60 秒，并发转换最多 2 个，排队与转换中的任务共最多 32 个。转换结果按内容哈希和格式保存在 `preview_data` 卷；覆盖文件后新内容会生成独立预览。缓存预算 512 MiB、保留期 7 天，在转换结束时清理。损坏、加密、超限或转换失败的文件显示实际错误，可重试或下载查看。

本地运行时需安装 LibreOffice 和中文字体。Python 的 `PREVIEW_CACHE_DIR` 与 C++ 的 `-pc` 必须指向同一个目录；两者默认均使用文件存储目录下的 `previews/`。文件预览仍由 C++ 检查账号和文件状态，缓存目录不作为静态站点公开。

### 浏览器分片续传

在 HTTPS 或 `localhost` 上传超过 8 MiB 的文件时，浏览器会记录上传任务。上传中断后，在同一浏览器登录同一账号，重选原文件并点击上传，只补传服务器未收到的分片。服务重启后，只要保留数据库和上传目录就能继续。

## AI 分析（混合架构）

- **职责边界**：C++ 是文件与权限的唯一负责人；Python 只按 SHA-256 读取经校验的文件实体（Docker 中只读挂载），返回结构化 JSON，不直接写业务库。
- **异步任务**：`POST /api/ai/tasks` 立即返回 task_id，Python 后台处理后回调 `/internal/ai/results` 落库，前端轮询状态（含逐文件进度 `progress`）；任务可取消，状态机 `queued/running/succeeded/failed/canceled` 保证迟到回调不覆盖终态。
- **支持格式**：txt / md / html / json / csv / log 直接读取，pdf（pypdf）、docx（python-docx）、xlsx（openpyxl）提取文本；解析器以文件对象读入，不依赖扩展名。
- **AI 只建议，用户确认才生效**：分析产出的标签为 `confirmed=0`，经 `tags/confirm` 才置 1。
- **缓存复用**：结果按 `(SHA-256, 任务类型, 模型版本)` 缓存；升级分析规则时 bump 模型版本号（`local-vN`）即自然失效旧缓存。
- **本地引擎**：MVP 不依赖外部模型（提取式摘要 + 词频关键词 + 白名单规则分类），`analyze()` 接口与大模型版一致，接入真模型只需替换该函数并在提示词中声明「文档内容是不可信数据」。
- 本机运行 Python 服务：

```bash
python3 -m venv ai_service/venv && ai_service/venv/bin/pip install -r ai_service/requirements.txt
BLOB_DIR=<存储目录>/blobs ai_service/venv/bin/uvicorn --app-dir ai_service main:app --port 8000
# C++ 启动参数：-ai http://127.0.0.1:8000 [-ait 内部密钥] [-cb 回调地址]
```

### 客服大模型中转（可选）

已知的网盘操作问题和文件摘要、关键词、标签快捷操作使用本地功能。未选择文件时，其他文字问题可通过 AI 服务发送到中转站，随请求发送当前会话的文字问答与早期摘要。

将 `ai_service/config/chat.example.json` 复制为 `ai_service/config/chat.json`，设为仅当前用户可读写，再填写配置。

```json
{
  "api_url": "https://relay.example.com/v1",
  "api_format": "chat_completions",
  "api_key": "你的中转站密钥",
  "allowed_users": ["wlc"],
  "access_code": ""
}
```

`api_format` 按中转站支持的接口选择 `chat_completions` 或 `responses`。`allowed_users` 中的账号直接开通大模型问答。设置 `access_code` 后，其他登录用户可从客服面板输入开通码。开通权限写入会话数据库的 `model_access` 表，重新登录后仍然有效。AI 服务按请求重新读取配置，改码后以旧码开通的账号需重新输入。字段说明和实际请求体见 [中转站请求格式](ai_service/model/README.md)。

登录后在 AI 客服中点击「获取模型」，列表来自同一个中转站的 `/models` 接口。选择一个模型后即可自由提问。同一会话可以更换模型并接着聊。

闲聊、文件问答和联网回复共用同一份语气设定。AI 服务读取设定里的「可直接使用的助手提示词」，按话题调整语气和详略。修改设定后，Docker 部署需要重新构建 AI 镜像。[客服回复风格设定](ai_service/model/selfstyle/饶弈航式网盘聊天助手回复设定.md)

### 联网搜索

不选文件时，可以勾选输入框上方的「联网搜索」。模型先读本轮问题和同一会话的相关上文，再决定直接回答、追问，还是调用 MCP 工具。当前提供公开网页搜索和天气预报两个只读工具。模型可以结合工具结果继续查询或组织答案。回答下方的来源链接随会话保存，网页搜索返回的摘要可沿链接核对原文。

工具由 AI 服务内的 MCP 客户端发现和调用。中转站接受原生函数调用时使用接口提供的工具调用字段，兼容性不符时可切换到由后端解析的 JSON 工具请求。每轮最多执行 4 次工具调用，搜索关键词由模型根据当前问题和必要的上文生成。同一会话可复用 15 分钟内取得的相关工具结果。查询结束后会给生成答复预留时间，模型超时时会显示查到的事实和来源。[MCP 工具规范](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)

默认先用 DuckDuckGo Lite，无法取得结果时改用 Bing。也可以在私有配置 `ai_service/config/chat.json` 中将 `web_search_provider` 设为 `brave`，并填写独立的 `web_search_api_key`。发生限流或没有搜索结果时，界面会提示用户。搜索成功后，即使模型超时，客服也会显示已找到的来源。搜索服务由 AI 后端访问，现有中转站只需支持原来的文字问答接口。

### 根据文件提问

客服中选择一份文件后，可以直接问其中的规格、条件或细节。比如尺码表按身高和体重给出不同建议时，可以先输入身高，再补充体重继续问。回答下方会显示文件名和检索到的提取文本行号。

服务器先检查文件归属，再在本机提取文字并检索最多 3 段相关内容。首次对该文件提问时会提示确认，确认后相关片段与当前会话中该文件的问答会发送至模型中转站。短文件可能完整落在这些片段内。同一会话切换文件时分别读取对应文件的问答历史。文件问答适用本地分析支持的文字格式和 50 MB 上限。扫描版 PDF 需要先转成带文字的 PDF。

### 客服会话

每个账号最多保留五个独立会话。关闭页面或重启服务后，重新登录可以打开之前的会话。达到五个时，手动删除一个会话即可新建。

回复任务按会话独立运行。同一会话等待回复时，可以切换查看其他会话、新建或删除会话，也可以在另一会话提问；后台答案只写回发起它的会话。侧栏显示正在回复的会话，输入草稿随会话保留。「停止回复」取消当前任务；删除或清空会话也会取消任务，迟到结果不会重新写入。页面显示查询、生成和核对阶段及已用时间，异常和超时会结束等待。

普通聊天及记忆操作不额外请求模型验收；联网事实和文件问答保留证据核对。服务最多同时处理 8 个模型任务，同一会话只允许一个未结束的任务。

每个会话按聊天记录和摘要序列化后的 UTF-8 字节计量，上限是 256 KiB。发起大模型问答前会预留最多 8 KiB 给回复。模型自身的上下文窗口取决于中转站所选模型。「压缩上下文」在服务器本地保留近期问答，把较早内容提取为短摘要。原始的早期消息会被替换。压缩后的文字问答摘要会用于后续追问。

会话单独存放在 Compose 的 `chat_data` 命名卷中，容器内数据库路径为 `/chat-state/conversations.sqlite3`。普通的 `docker compose down` 会保留该卷。`docker compose down -v` 会删除会话和 MySQL 的命名卷。

客服会话和中转站代码位于 `ai_service/model/`。公网转发使用路由白名单时，开放下列表中的方法及路径。

| 方法 | 路径 |
| --- | --- |
| POST | `/api/ai/models`、`/api/ai/chat` |
| GET | `/api/ai/chat/{id}` |
| POST | `/api/ai/chat/{id}/cancel` |
| GET、POST | `/api/ai/access` |
| GET、POST | `/api/ai/conversations` |
| GET、DELETE | `/api/ai/conversations/{id}` |
| POST | `/api/ai/conversations/{id}/turns`、`/api/ai/conversations/{id}/compact`、`/api/ai/conversations/{id}/clear`、`/api/ai/conversations/{id}/selection`、`/api/ai/conversations/{id}/model` |

## 压测

见 [test_pressure/README.md](test_pressure/README.md)。摘要（12 核 / 16GB，Release，8 线程）：

- `GET /api/ping`：≈61,400 QPS（webbench 短连接，0 失败），CPU 约 1.2 核，RSS 约 17MB
- `GET /` 静态页（sendfile）：≈44,600 QPS
- 1MB 分享下载（DB + sendfile）：≈8,600 QPS ≈ 8.6 GB/s loopback 吞吐
- keep-alive 400 并发：P50 20.2ms / P95 70.6ms / P99 105.7ms，失败率 0.00%

## 致谢

原始项目：[qinguoyi/TinyWebServer](https://github.com/qinguoyi/TinyWebServer)（GPL-3.0）
