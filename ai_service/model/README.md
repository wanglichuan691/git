# 中转站配置和请求格式

把配置写在 `ai_service/config/chat.json`。可以从 [配置模板](../config/chat.example.json) 复制。JSON 使用双引号，字段之间用逗号分隔，最后一个字段后省略逗号。字段说明写在本文里，配置文件中省略 `//` 注释。

| 字段 | 怎么填 |
| --- | --- |
| `api_url` | 填中转站的 HTTPS 基础地址，例如 `https://relay.example.com/v1`。也接受完整的 `/chat/completions` 或 `/responses` 地址。 |
| `api_format` | 中转站文档写 Chat Completions 时填 `chat_completions`，写 Responses API 时填 `responses`。省略时默认使用 Chat Completions，完整地址以 `/responses` 结尾时自动使用 Responses。 |
| `api_key` | 填中转站发给你的密钥原文，程序会在请求头里添加 `Bearer`。 |
| `allowed_users` | 直接开通大模型问答的 TinyDrive 账号，例如 `["wlc"]`。可设为 `[]`，让用户通过开通码开通。 |
| `access_code` | 可选。填你设定的 15 至 128 字符开通码，区分大小写。通过 HTTPS 在「输入开通码」弹窗中提交后，权限会保存到当前账号。 |
| `web_search_provider` | 可选。默认为 `auto`（DuckDuckGo Lite 失败后切换到 Bing）。可指定 `duckduckgo`、`bing` 或 `brave`。 |
| `web_search_api_key` | 使用 `brave` 时填 Brave Search API Key。密钥写在服务器的私有配置中。 |

设置或更换 `access_code` 后立即生效。换成新码后，以旧码开通的账号须重新开通。清空 `access_code` 后，只有 `allowed_users` 中的账号可使用大模型问答。

模型由客服页面获取后选定。获取列表用 `GET /v1/models`，无 JSON 请求体。发问用下列两个格式之一。所有请求都由 AI 服务发送，密钥放在授权请求头中。

下方是首次提问的请求示例。追问时，后端从当前账号的当前会话读取历史，在最新的 `user` 消息之前加入已保存的 `user` 和 `assistant` 消息。压缩后的早期摘要也会随历史发送。用户确认文件问答后，最新的 `user.content` 是包含 `question` 和 `passages` 的 JSON 字符串，提供最多三个本机检索到的原文片段。文件问答仅带同一文件的历史。快捷摘要、关键词和标签分析的结果留在本机。

联网搜索模式向搜索服务发送当前问题，随后在中转请求的 `user.content` 中提供 `question` 和 `sources`。每个来源包括编号、标题、网页地址和搜索摘要。模型使用编号引用来源，数据库保存答案和可点击的来源链接。搜索和文件问答在界面中是互斥的。

搜索服务的接口说明见 [DuckDuckGo Lite 帮助](https://safe.duckduckgo.com/duckduckgo-help-pages/features/non-javascript) 和 [Brave Web Search API](https://api-dashboard.search.brave.com/documentation/services/web-search)。

「当前时间」「今天几号」等直接查询由服务器按北京时间回答。发送给模型的其他问题会附上本次请求的服务器时间，供日期和时间相关回答参考。

## Chat Completions

`POST /v1/chat/completions`

```json
{
  "model": "从列表里选择的模型 ID",
  "messages": [
    {"role": "system", "content": "你是 TinyDrive 网盘的客服助手。"},
    {"role": "user", "content": "请介绍一下自己。"}
  ],
  "max_tokens": 800
}
```

程序从 `choices[0].message.content` 读取回复。

## Responses

`POST /v1/responses`

```json
{
  "model": "从列表里选择的模型 ID",
  "instructions": "你是 TinyDrive 网盘的客服助手。",
  "input": [
    {"role": "user", "content": "请介绍一下自己。"}
  ],
  "max_output_tokens": 800,
  "stream": false,
  "store": false
}
```

程序读取 `output` 中的 `message`，拼接其中的 `output_text` 内容。所选中转站需要允许第三方应用通过非流式 JSON 调用。能获取模型列表只说明密钥可以查询模型，发问接口还会单独检查客户端及模型权限。

| 错误代码 | 含义 |
| --- | --- |
| `chat_completions_disabled` | 中转站已关闭 Chat Completions，按其文档把 `api_format` 改为 `responses`。 |
| `client_not_allowed` | 中转站限制客户端类型。若要连接 TinyDrive，请使用中转站允许第三方应用调用的接口。 |
