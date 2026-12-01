import json
import httpx

from ..tool_func import registry
from resource import config

TIMEOUT = 15
MAX_RESULTS = 5
SNIPPET_CHARS = 300
BOCHA_URL = "https://api.bochaai.com/v1/web-search"

def _search_bocha(query: str, n: int) -> list[dict]:
    """调用博查 web-search,返回统一结构。"""
    resp = httpx.post(
        BOCHA_URL,
        headers={
            "Authorization": f"Bearer {config.BOCHA_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "query": query,
            "summary": True,        # 让服务端生成摘要，比只给 snippet 信息量大
            "count": n,
            "page": 1,
        },
        timeout=TIMEOUT,
    )
    resp.raise_for_status()

    data = resp.json()
    # 博查有时 HTTP 200 但业务码非 0，要单独判
    if data.get("code") not in (200, 0):
        raise RuntimeError(f"bocha code={data.get('code')} msg={data.get('msg')}")

    pages = (data.get("data") or {}).get("webPages", {}).get("value") or []
    return [
        {
            "title": p.get("name", ""),
            "url": p.get("url", ""),
            "snippet": (p.get("summary") or p.get("snippet") or "")[:SNIPPET_CHARS],
            "date": p.get("datePublished", ""),
        }
        for p in pages
    ]


PROVIDERS = {"bocha": _search_bocha}


def handle_web_search(args, **kwargs):
    query = (args.get("query") or "").strip()
    if not query:
        return json.dumps({"error": "query 不能为空"}, ensure_ascii=False)

    fn = PROVIDERS.get(config.SEARCH_PROVIDER)
    if fn is None:
        return json.dumps(
            {"error": f"未知搜索服务: {config.SEARCH_PROVIDER}"}, ensure_ascii=False)

    if not config.BOCHA_API_KEY:
        return json.dumps({"error": "BOCHA_API_KEY 未配置"}, ensure_ascii=False)

    try:
        results = fn(query, MAX_RESULTS)
    except httpx.HTTPStatusError as exc:
        return json.dumps({
            "error": f"搜索接口返回 {exc.response.status_code}",
            "detail": exc.response.text[:200],
        }, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"error": f"搜索失败: {exc}"}, ensure_ascii=False)

    if not results:
        return json.dumps({"query": query, "results": [],
                           "note": "没有搜到结果，换个关键词试试"}, ensure_ascii=False)

    return json.dumps({"query": query, "results": results}, ensure_ascii=False)


registry.register(
    name="web_search",
    toolset="web",
    Executable_Role=(config.ROLE_MAIN, config.ROLE_EXPERT),
    schema={
        "name": "web_search",
        "description": (
            "在中文互联网上搜索信息,返回若干条网页的标题、URL 和摘要。"
            "适用于查询事实、最新消息、文档链接。"
            "query 用简洁关键词而不是整句提问，例如 'python asyncio 教程'。"
            "如果返回中包含 error 字段，说明搜索失败，应如实告诉用户而不是自行编造。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
            },
            "required": ["query"],
        },
    },
    handler=handle_web_search,
)
