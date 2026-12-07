# 前端与后端联调验收

验收日期：2026-12-07。保留现有目录、云盘、回收站、分享和 AI 页面布局。`web/` 是实际提供服务的前端；项目根目录的 `TinyDrive云盘-完整版.html` 是原始设计稿。

## 已接通的行为

| 功能 | 实际行为 |
| --- | --- |
| 注册、登录、退出 | 真实账号与会话；退出按钮撤销服务端会话，清除文件缓存；401 回到登录页 |
| 目录树 | 后端文件夹数据；三角只折叠，点名称进入目录；进入深层目录展开祖先 |
| 上传位置 | 上传下拉独立指定目录，小文件、秒传、分片合并均写入所选位置 |
| 多文件与失败重试 | 上传失败保留选择并显示错误；上传期间锁定文件选择和目标目录 |
| 同名文件 | 服务端返回 409；页面支持改名上传，或覆盖并将旧文件移入回收站 |
| 大文件续传 | 单文件不超过 200 MiB；任务身份包含账号、目标目录、文件名、大小、分片大小和内容哈希；刷新后只补缺失分片 |
| 搜索、筛选、排序 | 全盘搜索返回父目录路径；结果点击后定位；服务端排序、文件夹优先；旧请求不能覆盖新结果 |
| 列表与网格 | 同一份真实接口结果的两种展示 |
| 重命名、移动 | 持久化元数据；同层重名拒绝；移动检查目录循环；不修改内容的重复请求成功 |
| 预览与下载 | Markdown、文本/代码、PDF 和图片读取真实内容；失败展示重试；下载保留原文件名，支持 Range |
| Office 文档预览 | LibreOffice 异步转 PDF；排队提示、轮询、失败重试、关闭后停止请求；按内容哈希缓存，预览不修改原件 |
| 回收站 | 文件夹整树按批次软删、恢复、彻底删除和清空；恢复重名返回 409；原父目录不存在时恢复到根 |
| 30 天清理 | 服务启动时和每分钟扫描过期批次；清除记录，引用计数归零时删除磁盘 blob |
| 配额 | 从数据库计算，包含仍占磁盘的回收站文件；彻底删除后释放逻辑配额 |
| 分享创建和管理 | 有效期、永久分享、提取码、取消、访问数；区分已取消、已过期、文件已删除 |
| 分享刷新、移动与会话并发 | 分享独立刷新并显示结果；移动窗口内可新建目录；生成时可切换、新建、删除和清空会话，支持停止回复，详见[交互修复记录](interaction-fixes.md) |
| 公开提取页 | `/s/{token}` 显示真实提取页；无须登录，提取码校验后列出文件并提供下载 |
| 分享写权限 | 只读分享拒绝写入；可编辑分享支持替换原文件内容、在线编辑小文本，文件夹分享还支持新增文件；重新校验范围、期限和所有者配额 |
| AI 快捷按钮 | 摘要、关键词、分类与标签明确调用本地分析，不依赖按钮文案猜测操作；确认标签写入数据库 |
| AI 缓存 | 按当前内容哈希查询结果；同内容新文件可复用缓存；覆盖文件后不会显示旧内容的分析 |
| AI 会话 | 新建、删除、清空、压缩、文件选择和模型选择持久化，按账号隔离 |
| 模型和文件问答 | 通过现有私有中转配置取得真实模型并问答；文件问答返回来源行号；修正草稿和纠正答复误将对象作为字符串的问题 |
| 联网来源 | 工具取得的信息保留来源；模型以文字提及来源但省略编号时，页面仍能显示本轮实际验证过的工具链接 |
| 时间显示 | 目录和分享时间以明确 UTC 格式返回，浏览器按本地时区显示 |

所有公开写入同样使用流式临时文件，鉴权和长度预检在接收文件之前进行。请求失败、队列拒绝及连接提前关闭会清理已接收上传的临时文件。AI 取消后的迟到回调不能重写终态或插入建议标签。

## 验证方式

已在临时 MySQL、独立文件目录与独立会话数据库运行接口和浏览器测试，测试未使用现有用户文件。新增的自动化测试只使用新建测试账号；应优先指向独立测试服务。

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build -j4
# 两项数据库测试需独立测试库，已依次执行 sql/001 至 sql/009。
# 可用 TD_TEST_DB_HOST、TD_TEST_DB_USER、TD_TEST_DB_PASSWORD、TD_TEST_DB_NAME 覆盖默认测试库配置。
ctest --test-dir build --output-on-failure

ai_service/venv/bin/python -m unittest discover -s tests -p 'test_*.py'
node --test tests/upload_resume.test.cjs

TINYDRIVE_URL=http://127.0.0.1:19083 python3 tests/workspace_integration.py
TINYDRIVE_URL=http://127.0.0.1:19083 TINYDRIVE_LARGE_TESTS=1 \
  python3 tests/workspace_integration.py WorkspaceTests.test_large_stream_and_early_rejection

# Playwright 可安装在项目外；CHROMIUM_PATH 可指定已有 Chromium。
PLAYWRIGHT_MODULE=/path/to/playwright \
CHROMIUM_PATH=/path/to/chromium \
TINYDRIVE_URL=http://127.0.0.1:19083 node tests/workspace_e2e.cjs

# Office 专项浏览器测试：同样指定 Playwright/Chromium；Python 需要 docx/openpyxl。
PLAYWRIGHT_MODULE=/path/to/playwright \
CHROMIUM_PATH=/path/to/chromium \
TINYDRIVE_PYTHON=ai_service/venv/bin/python \
TINYDRIVE_URL=http://127.0.0.1:19083 node tests/office_preview_e2e.cjs
```

- C++：Debug 和静态 Release 构建各 6 项通过。
- Python：78 项通过，包含 Office 任务去重、缓存跨服务重启、超时终止进程、失败清理、队列限制，以及聊天任务隔离、取消、超时和异常终态。
- Node.js：4 项续传回归通过。
- 真实 HTTP：7 组测试通过（包括大文件边界）；验证 199 MiB 上传成功、201 MiB 在发送请求体之前拒绝；Office 专项实际转换 DOCX、XLSX、PPTX、RTF、ODT、ODS、ODP，校验 PDF 文字和中文、文档筛选、缓存复用、Range、账号隔离、删除/恢复与原件下载。
- Chromium：18 组页面场景通过，无未捕获页面异常，覆盖多级目录、指定位置上传、预览、下载、重命名、筛选排序、公开提取与编辑、取消分享、移动、恢复、上传失败重试、重名改名和覆盖、清空回收站、断网、请求乱序、刷新续传、AI 分析与标签、会话重载、退出和登录失效。
- Chromium Office 专项：11 组通过，覆盖上述七种实际文件、转换排队、超时后重试、关闭时停止轮询、损坏文件错误态和原件下载，无未捕获页面异常。排队与超时场景通过拦截响应稳定复现，实际转换和下载使用真实接口。
- 另外通过临时数据库调整删除时间，实测过期批次、文件记录、最后一个 blob 引用和磁盘文件全部清除；分享过期返回 410；上传临时目录无残片。
- 真实中转：获取 4 个模型，普通问答成功，文件问答命中测试文件内容并返回来源；联网天气查询调用真实工具并显示来源链接。测试使用独立配置副本和独立账号，未更改现有私有配置。

## 当前格式和外部服务限制

文本在线预览、公开在线文本编辑支持 512 KiB 以内内容。Office 在线预览支持 50 MiB 以内的 `doc/docx/xls/xlsx/ppt/pptx/odt/ods/odp/rtf`，单次转换限时 60 秒；解压后的总大小限制为 256 MiB，生成 PDF 限制为 100 MiB。转换组件缺失或服务不可用返回 503，损坏、格式不匹配或加密文件返回 422，转换超时返回 504；页面提供重试和原件下载。图片/PDF 预览由浏览器渲染，是否能直接展示 PDF 取决于浏览器能力。

Office 缓存通过 `preview_data` 命名卷共享：AI 可写，C++ 只读，分别使用 `PREVIEW_CACHE_DIR=/preview-cache` 和 `-pc /preview-cache`。转换时使用独立临时目录和用户配置，禁用宏、限制并发并清理失败残片。缓存目录不对外暴露，预览请求每次重新检查文件归属及删除状态。

普通模型、文件问答和联网回答使用现有中转配置及账号开通权限；响应速度、模型可用性和公网查询仍受外部服务影响，失败时页面展示真实错误，不返回模拟答复。

## 本机部署状态

已重新构建静态应用及含 LibreOffice 的 AI 镜像，并更新现有 Compose 的 `app`、`ai` 服务，创建并挂载 `preview_data` 缓存卷；MySQL 容器和原有持久化数据卷保留。服务入口为 `http://localhost:9000`。已检查 `/api/ping`、主页、分享脚本和 AI `/healthz`；运行中的二进制、前端及预览服务文件与工作区一致。更新后用独立测试账号实际验证 Word 转 PDF、中文提取、缓存、原件下载、未登录和跨账号拒绝访问，测试文档已彻底清理。应用使用内存登录会话，更新后原浏览器需要重新登录。

更新前运行容器的文件系统备份在 `/tmp/tinydrive-ui-audit/app-before.tar` 和 `/tmp/tinydrive-ui-audit/ai-before.tar`。已有工作区修改保留，本轮没有创建 Git 提交。

Office 续做前的本机回退镜像为 `tinywebserver-app:before-office-20261207`、`tinywebserver-ai:before-office-20261207`，记录位于 `/tmp/tinydrive-office-audit/rollback-images.json`；AI 当时的完整文件系统另存为该目录下的 `ai-before-resume.tar`。独立测试环境未使用现有用户文件或私有中转配置。
