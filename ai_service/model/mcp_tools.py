"""Read-only public-information tools exposed through MCP."""

from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import weather, web_search

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)


def create_server(search_provider, search_key):
    server = FastMCP("TinyDrive Public Information")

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
        """检索公开网页的标题、摘要和链接。查询地点、场馆、开放时间和其他公开信息。"""
        try:
            sources = await anyio.to_thread.run_sync(
                web_search.search, query.strip(), search_provider, search_key, abandon_on_cancel=True,
            )
            return {"sources": sources}
        except web_search.SearchError as exc:
            return {"error": str(exc)}

    return server
