"""Bounded search of public web snippets for TinyDrive chat."""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import unicodedata
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from xml.etree import ElementTree

_LITE_URL = "https://lite.duckduckgo.com/lite/"
_BING_URL = "https://www.bing.com/search"
_BING_HOSTS = {"www.bing.com", "cn.bing.com"}
_BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
_MAX_RESULTS = 4
_MAX_BYTES = 512 * 1024
_MAX_PAGE_BYTES = 1024 * 1024
_MAX_PAGE_CHARS = 12_000
_MAX_REDIRECTS = 3
_MAX_QUERY_CHARS = 400
_QUESTION_PREFIX = re.compile(r"^(?:(?:你好|您好|请问|我想知道|我想了解|帮我(?:查一下|查查|搜索|查)?|请帮我(?:查一下|搜索)?|能不能|能否|你能不能|你能|(?:如果|假如|假设)(?:我们|我)?(?:现在)?(?:在|去))[，,：:\s]*)+")
_QUESTION_END = re.compile(r"(?:可以吗|行不行|怎么样|吗|呢|呀|啊)[？?。！!\s]*$")
_QUESTION_FILLER = re.compile(r"有哪些|有没有|有什么|能不能|可以看")
_CHINESE_FILLER = re.compile(r"如果|假如|假设|请问|今天|现在|目前|最近|最新|哪些|哪个|有什么|什么|有没有|怎么|如何|能不能|适合|可以|一下")
_QUERY_WORD = re.compile(r"[a-z][a-z0-9]*|\d+(?:\.\d+)*|[\u3400-\u9fff]+")
_ENGLISH_FILLER = {"what", "which", "when", "where", "how", "does", "did", "is", "are", "the", "a", "an",
                   "i", "my", "in", "to", "for", "of", "can", "you", "and", "latest", "today", "please", "find"}


class SearchError(Exception):
    pass


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, address, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self):
        self.sock = socket.create_connection((self._address, self.port), self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self):
        self.sock = socket.create_connection((self._address, self.port), self.timeout, self.source_address)
        try:
            self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)
        except BaseException:
            self.close()
            raise


class _SearchRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        previous, target = urlsplit(req.full_url), urlsplit(newurl)
        if (previous.hostname not in _BING_HOSTS or target.hostname not in _BING_HOSTS
                or target.scheme != "https" or target.path != "/search"
                or target.username is not None or target.password is not None or target.port not in (None, 443)):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _LiteResults(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self._pending = None
        self._capture = None
        self._parts = []
        self._href = ""

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "a" and "result-link" in classes:
            self._capture = tag
            self._href = attributes.get("href") or ""
            self._parts = []
        elif tag == "td" and "result-snippet" in classes:
            self._capture = tag
            self._parts = []

    def handle_data(self, data):
        if self._capture:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag != self._capture:
            return
        text = "".join(self._parts)
        if tag == "a":
            self._pending = (text, _lite_destination(self._href))
        elif self._pending:
            title, url = self._pending
            self.results.append((title, url, text))
            self._pending = None
        self._capture = None


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


class _WebPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.title_parts = []
        self.descriptions = []
        self.has_scripts = False
        self._title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.has_scripts = True
        if tag == "meta" and not self._skip:
            attributes = dict(attrs)
            name = (attributes.get("name") or attributes.get("property") or "").lower()
            description = " ".join((attributes.get("content") or "").split())[:2000]
            if (name in ("description", "og:description", "twitter:description") and description
                    and description not in self.descriptions and len(self.descriptions) < 3):
                self.descriptions.append(description)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        self._title = tag == "title"
        if tag in ("p", "br", "div", "section", "article", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._title = False
        if tag in ("p", "div", "section", "article", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._title:
            self.title_parts.append(data)
        elif data:
            self.parts.append(data)


def _lite_destination(href):
    try:
        parsed = urlsplit(urljoin(_LITE_URL, href))
        if parsed.hostname in ("duckduckgo.com", "lite.duckduckgo.com"):
            return parse_qs(parsed.query).get("uddg", [""])[0] if parsed.path == "/l/" else ""
    except ValueError:
        return ""
    return href


def _public_url(value):
    if not isinstance(value, str) or len(value) > 1024 or "\\" in value or any(ord(c) <= 32 for c in value):
        return None
    try:
        url = urlsplit(value)
        host = (url.hostname or "").rstrip(".")
    except ValueError:
        return None
    if url.scheme not in ("http", "https") or url.username is not None or url.password is not None:
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".localhost", ".internal")) or host.rsplit(".", 1)[-1].isdigit():
            return None
    else:
        if not ip.is_global:
            return None
    return url._replace(fragment="").geturl()


def _read(url, headers):
    with urllib.request.build_opener(_SearchRedirects()).open(
            urllib.request.Request(url, headers=headers), timeout=6) as response:
        if response.status != 200:
            raise SearchError("搜索服务暂时限制了请求，请稍后再试。")
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise SearchError("搜索响应过长，请换个关键词。")
    return data


def get_json(endpoint, params):
    return json.loads(_read(endpoint + "?" + urlencode(params), {"Accept": "application/json"}))


def _global_address(parsed):
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        rows = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        addresses = []
        for row in rows:
            address = ipaddress.ip_address(row[4][0])
            if not address.is_global:
                raise SearchError("网页域名解析到了非公网地址，已拒绝访问。")
            addresses.append(address.compressed)
        if not addresses:
            raise SearchError("网页域名没有可用地址。")
        return addresses[0], port
    except SearchError:
        raise
    except (OSError, ValueError) as exc:
        raise SearchError("网页域名解析失败或地址无效。") from exc


def _open_public(url):
    parsed = urlsplit(url)
    address, port = _global_address(parsed)
    connection_type = _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection
    connection = connection_type(parsed.hostname, address, port, 10)
    target = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    if parsed.port is not None:
        host += f":{parsed.port}"
    try:
        connection.request("GET", target, headers={
            "Host": host,
            "Accept": "text/html,application/json,text/plain",
            "Accept-Encoding": "identity",
            "User-Agent": "TinyDrive/1.0",
            "Connection": "close",
        })
        response = connection.getresponse()
    except BaseException:
        connection.close()
        raise
    return connection, response


def fetch(url):
    current = _public_url(url)
    if not current:
        raise SearchError("这个网页地址无效或不允许访问。")
    try:
        for redirect_count in range(_MAX_REDIRECTS + 1):
            connection, response = _open_public(current)
            try:
                if response.status in (301, 302, 303, 307, 308):
                    if redirect_count >= _MAX_REDIRECTS:
                        raise SearchError("网页重定向次数过多。")
                    target = _public_url(urljoin(current, response.headers.get("Location") or ""))
                    if not target or (urlsplit(current).scheme == "https" and urlsplit(target).scheme != "https"):
                        raise SearchError("网页重定向目标无效或会降低连接安全性。")
                    current = target
                    continue
                if response.status == 429:
                    raise SearchError("网页请求过于频繁，请稍后再试。")
                if response.status != 200:
                    raise SearchError("网页读取失败，网站可能拒绝了访问。")
                content_type = response.headers.get_content_type()
                if content_type not in ("text/html", "application/json", "text/plain"):
                    raise SearchError("暂时只支持读取 HTML、JSON 和纯文本网页。")
                data = response.read(_MAX_PAGE_BYTES + 1)
                charset = response.headers.get_content_charset() or "utf-8"
                final_url = current
                break
            finally:
                connection.close()
        if len(data) > _MAX_PAGE_BYTES:
            raise SearchError("网页内容过大，请换一个页面。")
        raw = data.decode(charset, errors="replace")
        parser = None
        if content_type == "text/html":
            parser = _WebPage()
            parser.feed(raw)
            parser.close()
            raw = "".join(parser.parts)
            title = " ".join("".join(parser.title_parts).split())[:160]
        else:
            title = final_url
        text = "\n".join(line for line in (" ".join(line.split()) for line in raw.splitlines()) if line)
        content_kind = "body"
        if not text and parser is not None and parser.descriptions:
            content_kind = "metadata"
            text = ("以下仅为网页标题和简介，未取得完整正文。\n"
                    + (f"网页标题：{title}\n" if title else "")
                    + "网页简介：" + "\n".join(parser.descriptions))
        if not text:
            if parser is not None and parser.has_scripts:
                raise SearchError("网页返回了脚本加载框架，正文需要运行 JavaScript，当前未取得可读正文。")
            raise SearchError("网页里没有可读取的正文。")
        title = title or final_url
        return {
            "title": title,
            "url": final_url,
            "text": text[:_MAX_PAGE_CHARS],
            "content_kind": content_kind,
            "truncated": len(text) > _MAX_PAGE_CHARS,
            "sources": [{"title": title, "url": final_url, "snippet": text[:500]}],
        }
    except SearchError:
        raise
    except (OSError, ValueError, LookupError, UnicodeError, AssertionError, http.client.HTTPException) as exc:
        raise SearchError("网页暂时无法读取，请稍后重试。") from exc


def prepare_query(question):
    text = unicodedata.normalize("NFKC", question).strip()
    text = _QUESTION_PREFIX.sub("", text)
    text = _QUESTION_END.sub("", text)
    text = _QUESTION_FILLER.sub(" ", text)
    return " ".join(re.split(r"[，,。？?！!；;\s]+", text)).strip()


def _search_terms(query):
    text = _CHINESE_FILLER.sub(" ", query.casefold())
    terms = []
    for word in _QUERY_WORD.findall(text):
        if "\u3400" <= word[0] <= "\u9fff":
            terms.extend(word[i:i + 2] for i in range(len(word) - 1))
        elif word not in _ENGLISH_FILLER:
            terms.append(word)
    return list(dict.fromkeys(terms))


def _relevance(terms, title, snippet):
    if not terms:
        return 0
    title = unicodedata.normalize("NFKC", title).casefold()
    text = title + " " + unicodedata.normalize("NFKC", snippet).casefold()
    matches = sum(term in text for term in terms)
    if matches < min(2, len(terms)) or (terms[0] not in text and matches < 3):
        return 0
    return matches + 2 * sum(term in title for term in terms)


def _plain(value):
    if not isinstance(value, str):
        return ""
    parser = _PlainText()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def _brave(query, api_key):
    if not api_key:
        raise SearchError("管理员尚未配置 Brave Search API Key。")
    url = _BRAVE_URL + "?" + urlencode({"q": query, "count": 8, "result_filter": "web"})
    response = json.loads(_read(url, {"Accept": "application/json", "X-Subscription-Token": api_key}))
    return [(_plain(item.get("title")), item.get("url"), _plain(item.get("description")))
            for item in response.get("web", {}).get("results", []) if isinstance(item, dict)]


def _duckduckgo(query):
    url = _LITE_URL + "?" + urlencode({"q": query})
    response = _read(url, {"Accept": "text/html", "User-Agent": "TinyDrive/1.0"})
    parser = _LiteResults()
    parser.feed(response.decode(errors="replace"))
    parser.close()
    return parser.results


def _bing(query):
    url = _BING_URL + "?" + urlencode({"format": "rss", "q": query})
    data = _read(url, {"Accept": "application/rss+xml", "User-Agent": "TinyDrive/1.0"})
    if b"<!DOCTYPE" in data.upper() or b"\0" in data:
        raise SearchError("搜索服务返回了不支持的内容。")
    root = ElementTree.fromstring(data)
    return [(_plain(item.findtext("title")), item.findtext("link"), _plain(item.findtext("description")))
            for item in root.findall("./channel/item")]


def search(query, provider="auto", api_key=""):
    if len(query) > _MAX_QUERY_CHARS:
        raise SearchError(f"联网搜索支持 {_MAX_QUERY_CHARS} 字符以内的问题。")
    if provider == "auto":
        try:
            return search(query, "duckduckgo")
        except SearchError:
            return search(query, "bing")
    query = prepare_query(query)
    terms = _search_terms(query)
    if not terms:
        raise SearchError("请补充想查询的主题、地点或关键词。")
    try:
        if provider == "duckduckgo":
            rows = _duckduckgo(query)
        elif provider == "bing":
            rows = _bing(query)
        elif provider == "brave":
            rows = _brave(query, api_key)
        else:
            raise SearchError("联网搜索服务尚未配置，请联系管理员。")
    except urllib.error.HTTPError as exc:
        with exc:
            if provider == "brave" and exc.code in (401, 403):
                raise SearchError("搜索鉴权失败，请检查 Brave Search API Key。") from exc
            if exc.code == 429:
                raise SearchError("搜索请求过于频繁，请稍后再试。") from exc
        raise SearchError("搜索服务暂时不可用，请稍后再试。") from exc
    except (OSError, ValueError, TypeError, AttributeError, ElementTree.ParseError, AssertionError) as exc:
        raise SearchError("搜索服务暂时未返回可用数据，请稍后再试。") from exc

    ranked = []
    seen = set()
    for title, raw_url, snippet in rows:
        url = _public_url(raw_url)
        title = " ".join(title.split())[:160]
        snippet = " ".join(snippet.split())[:500]
        if not url or url in seen or not title or not snippet:
            continue
        relevance = _relevance(terms, title, snippet)
        if not relevance:
            continue
        seen.add(url)
        ranked.append((relevance, {"title": title, "url": url, "snippet": snippet}))
    if not ranked:
        raise SearchError("暂未找到与问题相关的网页，试试更具体的关键词。")
    ranked.sort(key=lambda item: -item[0])
    return [dict(source, id=index) for index, (_, source) in enumerate(ranked[:_MAX_RESULTS], 1)]
