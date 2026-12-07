"""Book discovery through the public Open Library catalog."""

from . import web_search

_SEARCH_URL = "https://openlibrary.org/search.json"


def search(query):
    query = " ".join(query.split())
    if not 2 <= len(query) <= 120:
        raise web_search.SearchError("书籍关键词需要 2 至 120 个字符。")
    try:
        data = web_search.get_json(_SEARCH_URL, {
            "q": query,
            "limit": 3,
            "fields": "key,title,author_name,first_publish_year,edition_count",
        })
        books = []
        sources = []
        for item in data.get("docs", []):
            title = item.get("title")
            key = item.get("key")
            if not isinstance(title, str) or not isinstance(key, str) or not key.startswith("/works/"):
                continue
            url = web_search._public_url("https://openlibrary.org" + key)
            if not url:
                continue
            authors = item.get("author_name") or []
            author = "、".join(authors[:2]) if isinstance(authors, list) else "作者未知"
            year = item.get("first_publish_year") or "年份未知"
            editions = item.get("edition_count") or 0
            book = {"title": title[:160], "author": author[:160], "first_publish_year": year, "url": url}
            books.append(book)
            sources.append({
                "title": f"{title} · {author}",
                "url": url,
                "snippet": f"首版：{year}；Open Library 收录 {editions} 个版本。",
            })
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise web_search.SearchError("书籍目录暂时无法查询，请稍后再试。") from exc
    if not books:
        raise web_search.SearchError("没有找到相关书籍，可以换作者、书名或类型关键词。")
    return {"books": books, "sources": sources}
