"""Memory and public-information tools exposed through MCP."""

from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import books, memories, weather, web_search

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)


def create_server(search_provider, search_key, owner_id=None, allow_web=True, memory_question=""):
    server = FastMCP("TinyDrive Companion")

    if owner_id is not None:
        @server.tool(annotations=_WRITE)
        async def remember_user(
            category: Annotated[Literal["preference", "profile", "topic"], Field(
                description="preference 为兴趣偏好，profile 为长期个人信息，topic 为聊到一半的话题")],
            content: Annotated[str, Field(min_length=2, max_length=160, description="一条简洁、明确的用户信息")],
        ) -> dict[str, Any]:
            """保存用户主动分享的长期兴趣、偏好、个人资料或待继续话题；不要保存密钥和敏感信息。"""
            if not memories.can_save(memory_question):
                return {"error": "这条信息是否适合长期记住还不确定，请先询问用户是否要记住。"}
            try:
                return await anyio.to_thread.run_sync(memories.add, owner_id, category, content, abandon_on_cancel=True)
            except memories.MemoryError as exc:
                return {"error": str(exc)}

        @server.tool(annotations=_READ_ONLY)
        async def list_memories() -> dict[str, Any]:
            """查看当前用户保存的记忆及编号，用户询问记得什么或要修改、删除时先调用。"""
            if not memories.can_manage(memory_question):
                return {"error": "只有用户询问或要求管理记忆时才能查看记忆列表。"}
            return await anyio.to_thread.run_sync(memories.show, owner_id, abandon_on_cancel=True)

        @server.tool(annotations=_WRITE)
        async def update_memory(
            view_id: Annotated[str, Field(min_length=32, max_length=32, description="list_memories 本次返回的 view_id")],
            ref: Annotated[int, Field(gt=0, description="list_memories 本次展示中的 ref 编号")],
            content: Annotated[str, Field(min_length=2, max_length=160, description="修改后的完整记忆内容")],
            category: Literal["preference", "profile", "topic"] | None = None,
        ) -> dict[str, Any]:
            """按本次列表的 view_id 和 ref 修改记忆，仅在用户明确要求修改或纠正时使用。"""
            if not memories.can_manage(memory_question):
                return {"error": "只有用户明确要求修改记忆时才能执行此操作。"}
            try:
                return await anyio.to_thread.run_sync(
                    memories.update_view, owner_id, view_id, ref, content, category, abandon_on_cancel=True,
                )
            except memories.MemoryError as exc:
                return {"error": str(exc)}

        @server.tool(annotations=_DELETE)
        async def forget_memory(
            view_id: Annotated[str, Field(min_length=32, max_length=32, description="list_memories 本次返回的 view_id")],
            ref: Annotated[int, Field(gt=0, description="list_memories 本次展示中的 ref 编号")],
        ) -> dict[str, Any]:
            """按本次列表的 view_id 和 ref 删除记忆，仅在用户明确要求忘记或删除时使用。"""
            if not memories.can_manage(memory_question):
                return {"error": "只有用户明确要求忘记或删除记忆时才能执行此操作。"}
            try:
                return await anyio.to_thread.run_sync(memories.delete_view, owner_id, view_id, ref, abandon_on_cancel=True)
            except memories.MemoryError as exc:
                return {"error": str(exc)}

    if allow_web:
        @server.tool(annotations=_READ_ONLY)
        async def get_weather(
            city: Annotated[str, Field(min_length=2, max_length=60, description="城市名，例如重庆或 Paris, France")],
            day_offset: Annotated[int, Field(ge=0, le=2, description="当地今天为 0、明天为 1、后天为 2")] = 0,
            period: Literal["all", "remaining", "morning", "afternoon", "evening"] = "all",
        ) -> dict[str, Any]:
            """查询指定城市的实况、天气预报和来源。可按时段查降水、风速和天气状况。"""
            try:
                return await anyio.to_thread.run_sync(weather.forecast, city.strip(), day_offset, period, abandon_on_cancel=True)
            except web_search.SearchError as exc:
                return {"error": str(exc)}

        @server.tool(annotations=_READ_ONLY)
        async def search_web(
            query: Annotated[str, Field(min_length=2, max_length=240, description="用于检索公开网页的关键词")],
        ) -> dict[str, Any]:
            """检索公开网页的标题、摘要和链接。只在新闻、近期事件、冷门知识或明确要求查证时使用。"""
            try:
                sources = await anyio.to_thread.run_sync(
                    web_search.search, query.strip(), search_provider, search_key, abandon_on_cancel=True,
                )
                return {"sources": sources}
            except web_search.SearchError as exc:
                return {"error": str(exc)}

        @server.tool(annotations=_READ_ONLY)
        async def read_webpage(
            url: Annotated[str, Field(min_length=12, max_length=1024, description="搜索已知或用户提供的公网 http(s) 地址")],
        ) -> dict[str, Any]:
            """读取公网网页正文；搜索结果摘要不足或用户给出具体链接时使用，不要访问内网地址。"""
            try:
                return await anyio.to_thread.run_sync(web_search.fetch, url.strip(), abandon_on_cancel=True)
            except web_search.SearchError as exc:
                return {"error": str(exc)}

        @server.tool(annotations=_READ_ONLY)
        async def search_books(
            query: Annotated[str, Field(min_length=2, max_length=120, description="书名、作者或书籍类型关键词")],
        ) -> dict[str, Any]:
            """通过 Open Library 查询书籍、作者和首版年份，用于聊书或给出有依据的书籍推荐。"""
            try:
                return await anyio.to_thread.run_sync(books.search, query.strip(), abandon_on_cancel=True)
            except web_search.SearchError as exc:
                return {"error": str(exc)}

    return server
