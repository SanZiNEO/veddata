"""Discover tools — API data discovery, inspection, search, export, and request."""

import asyncio
import json as _json
import re
import time

from veddata import limits, observation, paths, state, watch_policy
from veddata.browser import BrowserSession
from veddata.network_monitor import NetworkMonitor
from veddata.export import Exporter
from veddata.requester import exec_request
from veddata.tool_report import ToolReport
from veddata.watch_engine import WatchEngine


def _parse_indices(index: int, indices: str) -> list[int]:
    if indices:
        return [int(x.strip()) for x in indices.split(",") if x.strip()]
    if index:
        return [index]
    return []


@state.mcp.tool()
def ved_apis(
    keyword: str | None = None,
    tab: str = "",
    offset: int = 0,
    limit: int = limits.LIST_LIMIT,
) -> str:
    """列出已捕获的所有数据。包括网络请求、DOM 内嵌数据、JS 变量等。每条记录标注触发时机，不贴类型标签。

    Args:
        keyword: 按 path 或响应体过滤（可选）。
        tab: CDP short ID（空 = 当前激活 tab）。
        offset: 从第几条开始（默认 0）。
        limit: 本次返回条数（默认 30）。

    Returns:
        分页清单；页脚给出续读用的 offset。记录都留在服务端，随时可以再取。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data captured yet."
    rows = [ln for ln in pool.list_apis(keyword=keyword, tab_id=tab_id).splitlines() if ln.strip()]
    if not rows:
        return f"{state.prefix(tab_id)}\nNo APIs captured yet."
    page, footer = limits.paginate(rows, offset, limit, unit="条")
    return f"{state.prefix(tab_id)}\n" + "\n".join(page) + f"\n{footer}"


@state.mcp.tool()
def ved_inspect(index: int = 0, detail: str = "preview", tab: str = "", indices: str = "") -> str:
    """Show full request and response details for one or more APIs.

    Args:
        index: API ID (from ved_apis output). Use 0 when using indices.
        detail: "preview" or "full".
        tab: CDP short ID (empty = current active tab).
        indices: Comma-separated API IDs (e.g. "2,4"). Overrides index.

    Returns:
        Request/response details per record.
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data."

    ids = _parse_indices(index, indices)
    parts = [state.prefix(tab_id)]
    for n in ids:
        record = pool.get_record(n, tab_id)
        if not record:
            parts.append(f"API #{n} not found.")
            continue
        if len(ids) > 1:
            parts.append(f"\n--- API #{n} ---")
        parts.append(pool.inspect(n, detail=detail, tab_id=tab_id))
    if not ids:
        parts.append("Provide index (from ved_apis) or indices.")
    return "\n".join(parts)


@state.mcp.tool()
async def ved_search(keyword: str, tab: str = "") -> str:
    """在已捕获的所有数据中搜索关键词。包括网络请求、DOM 内嵌 JSON、页面渲染文本和 JS 全局变量。

    Supports comma-separated keywords for OR search.

    Args:
        keyword: Search term, or comma-separated terms for OR logic.
        tab: CDP short ID (empty = current active tab).

    Returns:
        Matching data sources.
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data."

    keywords = [k.strip() for k in keyword.split(",") if k.strip()]
    lines = [state.prefix(tab_id), ""]

    api_lines = []
    for kw in keywords:
        result = pool.list_apis(keyword=kw, tab_id=tab_id)
        if result and result != "No APIs captured yet.":
            if result not in api_lines:
                api_lines.append(result)
    if api_lines:
        lines.append("=== API Matches ===")
        lines.extend(api_lines)
        lines.append("")

    registry = state._script_registries.get(tab_id)
    if registry:
        script_lines = []
        for kw in keywords:
            for group in registry.search(kw):
                url = group["url"]
                script_lines.append(f"  {url} ── {len(group['matches'])} matches")
                for m in group["matches"][:5]:
                    script_lines.append(f"    行 {m['line']}: {m['text'][:120]}")
        if script_lines:
            lines.append("=== Script Matches ===")
            lines.extend(script_lines)
            lines.append("")

    tree = state._dom_trees.get(tab_id)
    if tree:
        for kw in keywords:
            matches = tree.search(kw)
            if matches:
                lines.append("")
                lines.append(f"=== DOM Matches ({kw}) ===")
                for path, node in matches[:20]:
                    summary = node.text[:60] if node.text else ""
                    lines.append(f"  {path}" + (f'  "{summary}"' if summary else ""))
                if len(matches) > 20:
                    lines.append(f"  ... and {len(matches) - 20} more")

    if len(lines) <= 2:
        return f"{state.prefix(tab_id)}\nNo matches for '{keyword}'."

    display = keyword if len(keywords) == 1 else f"{len(keywords)} keywords: {', '.join(keywords)}"
    lines.insert(1, f'Search results for {display}:')
    return "\n".join(lines)


@state.mcp.tool()
async def ved_context(keyword: str, tab: str = "") -> str:
    """Search all data sources for keyword, returning field paths and values.

    Args:
        keyword: Search term, or comma-separated terms for OR logic.
        tab: CDP short ID (empty = current active tab).

    Returns:
        Detailed field paths and sample values.
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data."

    keywords = [k.strip() for k in keyword.split(",") if k.strip()]
    results = []

    for kw in keywords:
        results.extend(pool.find_context(kw, tab_id=tab_id))

    registry = state._script_registries.get(tab_id)
    if registry:
        for kw in keywords:
            for group in registry.search(kw):
                for m in group["matches"][:5]:
                    results.append({
                        "source": f"[源码] {group['url']}:{m['line']}",
                        "field": "",
                        "value": m["text"],
                    })

    tree = state._dom_trees.get(tab_id)
    if tree:
        for kw in keywords:
            matches = tree.search(kw)
            if matches:
                value = "\n".join(f"  {p}" + (f'  "{n.text[:60]}"' if n.text else "") for p, n in matches[:20])
                results.append({"source": f"[DOM] ({kw})", "field": "", "value": value})

    if not results:
        return f"{state.prefix(tab_id)}\nNo matches found."

    display = keyword if len(keywords) == 1 else f"{len(keywords)} keywords: {', '.join(keywords)}"
    lines = [state.prefix(tab_id), f'Context for {display}:', ""]
    for i, r in enumerate(results[:30]):
        lines.append(f"--- Match #{i+1} ---")
        lines.append(f"Source: {r['source']}")
        if r.get("field"):
            lines.append(f"Field:  {r['field']}")
        lines.append(f"Value:  {r['value']}")
        lines.append("")
    if len(results) > 30:
        lines.append(f"... and {len(results) - 30} more")
    return "\n".join(lines)


@state.mcp.tool()
def ved_export(index: int = 0, format: str = "both", tab: str = "", indices: str = "", output_dir: str | None = None) -> str:
    """导出捕获到的 API 数据源（一个或多个）。

    Args:
        index: API ID（来自 ved_apis 输出）。用 indices 时传 0。
        format: "raw" | "compact" | "both"（默认 both）。compact 只返回字段文档，不写盘。
        tab: CDP short ID（空 = 当前激活 tab）。
        indices: 逗号分隔的 API ID（如 "2,4"），优先于 index。
        output_dir: 本次落盘目录（**绝对路径**），覆盖启动参数 --response-dir。

    Returns:
        导出结果，含已保存文件的绝对路径和/或字段文档。

    文件名：``<站点名>_<接口名>_<YYYYMMDD-HHMMSS>.json``。
    format 含 raw 时需要能解析出落盘目录（output_dir 或 --response-dir），否则报错。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data to export."

    ids = _parse_indices(index, indices)
    exporter = state.get_exporter()
    if format in ("raw", "both"):
        try:
            exporter.resolve_dir(output_dir)
        except paths.PathError as exc:
            return str(exc)
    parts = [state.prefix(tab_id)]
    exported = 0
    for n in ids:
        record = pool.get_record(n, tab_id)
        if not record:
            parts.append(f"API #{n} not found.")
            continue
        if len(ids) > 1:
            parts.append(f"\n--- API #{n} ---")
        parts.append(exporter.export(record, format, output_dir))
        exported += 1
    if len(ids) > 1:
        parts.insert(1, f"Batch export: {exported}/{len(ids)}.")
    return "\n".join(parts)


@state.mcp.tool()
def ved_export_all(format: str = "both", tab: str = "", output_dir: str | None = None) -> str:
    """一次导出当前 tab 捕获到的所有 API 数据源。

    Args:
        format: "raw" | "compact" | "both"（默认 both）。compact 只返回字段文档，不写盘。
        tab: CDP short ID（空 = 当前激活 tab）。
        output_dir: 本次落盘目录（**绝对路径**），覆盖启动参数 --response-dir。

    Returns:
        导出摘要（含落盘目录）。

    文件名：``<站点名>_<接口名>_<YYYYMMDD-HHMMSS>.json``。
    format 含 raw 时需要能解析出落盘目录（output_dir 或 --response-dir），否则报错。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.current_tab_id()
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab
    pool = state.get_pool()
    if not pool:
        return "No data to export."

    exporter = state.get_exporter()
    records = pool.get_by_tab(tab_id)
    if not records:
        return f"{state.prefix(tab_id)}\nNo APIs captured yet."

    save_dir = None
    if format in ("raw", "both"):
        try:
            save_dir = exporter.resolve_dir(output_dir)
        except paths.PathError as exc:
            return str(exc)

    results = []
    for record in records:
        try:
            exporter.export(record, format, output_dir)
            results.append(f"  [{record['id']}] {record['method']} {record['path']}  -> exported")
        except Exception as e:
            results.append(f"  [{record['id']}] {record['method']} {record['path']}  -> FAILED: {e}")

    lines = [
        state.prefix(tab_id),
        f"Batch export complete: {len(results)} APIs.",
    ]
    if save_dir:
        lines.append(f"Output directory: {save_dir}")
    lines.append("")
    lines.extend(results)
    return "\n".join(lines)


@state.mcp.tool()
async def ved_peek(url: str, path_contains: str | None = None, method: str | None = None) -> str:
    """快速探测指定 URL 的数据源。打开页面 → 自动捕获 API → 返回字段文档。

    Args:
        url: Target page URL.
        path_contains: Optional API path filter (e.g. "/search/notes").
        method: Optional HTTP method filter ("GET" or "POST").

    Returns:
        API inspect details and field document, or list of captured APIs.
    """
    if not state._browser:
        state._browser = BrowserSession()

    pool = state.get_pool()
    if not pool:
        pool = NetworkMonitor()
        state.set_pool(pool)

    try:
        await state._browser.open(url)
        await asyncio.sleep(3)

        tab_id = state._browser.current_tab_id()
        records = pool.get_by_tab(tab_id)

        if not records:
            return "No JSON API requests were captured on this page."

        if path_contains:
            matches = [r for r in records if path_contains.lower() in r["path"].lower()]
            if method:
                matches = [r for r in matches if r["method"].upper() == method.upper()]
        else:
            matches = records[:1]

        if not matches:
            lines = [f"No API matching path='{path_contains}'"
                     + (f" method={method}" if method else "") + ".",
                     f"Captured {len(records)} APIs:",
                     "", pool.list_apis(tab_id=tab_id)]
            return f"{state.prefix(tab_id)}\n" + "\n".join(lines)

        target = matches[0]
        exporter = Exporter()
        inspect_text = pool.inspect(target["id"], tab_id=tab_id)
        compact_text = exporter.compact(target)
        return f"{state.prefix(tab_id)}\n=== Matched API #{target['id']} ===\n{inspect_text}\n\n=== Field Document ===\n{compact_text}"

    except Exception as e:
        return ToolReport(f"ved_peek failed: {e}", ok=False)


@state.mcp.tool()
async def ved_request(
    index: int = 0,
    url: str = "",
    method: str = "GET",
    params: str = "",
    body: str = "",
    headers: str = "",
    tab: str = "",
    raw: bool = False,
) -> str:
    """Send a test HTTP request — replay from captured API or fully custom.

    Three modes:
    1. Replay: index=3, params='{"page":2}' — 用 API #3 的 URL/method/headers 作底，
       params/headers 在其上**覆盖或删除**。
    2. Manual: url="...", method="POST", body="..." — fully custom。
    3. Raw: index=3, raw=true, headers='{"cookie":"sessionid=..."}' — 原样发出：
       不继承捕获记录的头/参数/body，不注入 cookie 与 XSRF，只发你给的东西。

    覆盖语义：``params`` / ``headers`` 里 **值为 null 表示删掉该键**，其余为设置/覆盖。
    非 raw 模式下 cookie 默认由浏览器实时同步；你显式给的 ``cookie`` 头优先于它。

    返回里会回显**实际发出的请求**（方法、最终 URL、请求头及每个头的来源、参数），
    以及被删除 / 未发送的键 —— 用它可以判断"哪些东西是必需的"。

    Args:
        index: API record number to replay (0 = manual mode).
        url: Request URL (manual mode).
        method: HTTP method (default "GET").
        params: JSON string of query parameters; ``null`` 值删除该键。
        body: JSON string of request body.
        headers: JSON string of extra headers; ``null`` 值删除该键。
        tab: CDP short ID for cookie sync (empty = current active tab).
        raw: 原样发出（见模式 3）。

    Returns:
        Formatted response with status, time, response headers, and body.
    """
    tab_id = state._browser.current_tab_id() if state._browser else ""
    if tab:
        tab_id = state._browser.resolve_tab_id(tab) or tab

    if index:
        pool = state.get_pool()
        record = pool.get_record(index, tab_id) if pool else None
        if not record:
            return f"API #{index} not found."
        result = await exec_request(
            record=record,
            override_params=params,
            override_body=body,
            override_headers=headers,
            tab_id=tab_id,
            raw=raw,
        )
    elif url:
        result = await exec_request(
            record={"url": url, "method": method},
            override_params=params,
            override_body=body,
            override_headers=headers,
            tab_id=tab_id,
            raw=raw,
        )
    else:
        return "Provide index (replay) or url (manual)."
    return result


# ---- Phase 4: 批量观测 + 脚本分析 ----


async def _get_watch_engine(tab_id: str):
    """Get (or lazily create) the WatchEngine for a tab."""
    engine = state._watches.get(tab_id)
    if engine is not None:
        return engine
    page = await state._browser.get_page_by_id(tab_id)
    if page is None:
        return None
    registry = state._script_registries.get(tab_id)
    cdp = registry._cdp if registry else await page.context.new_cdp_session(page)
    engine = WatchEngine(page, cdp, registry)
    state._watches[tab_id] = engine
    return engine


def _max_hits(raw) -> int:
    """观测点的 max 字段：默认 1（只记第一次）；0 = 不限；非法值回落到 1。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 1
    return 0 if value == 0 else max(1, value)


async def _require_script_read(tab_id: str, url: str, line: int) -> str | None:
    """先读后打：没读过该脚本就拒绝打 JS 观测点。

    返回面向模型的错误文案；``None`` 表示通过。
    """
    registry = state._script_registries.get(tab_id)
    source = None
    if registry is not None:
        try:
            source = await registry.get_source(url)
        except Exception:
            source = None
    try:
        watch_policy.check_read(tab_id, url, source)
    except watch_policy.WatchPolicyError as exc:
        return watch_policy.remediate(exc, url, line)
    return None


def _format_watch_report(snapshots: list[dict], limit: int = 5) -> str:
    total = len(snapshots)
    shown = snapshots[: limits.clamp(limit, low=1, high=50, default=5)]
    lines = [f"Watch snapshots ({total}):", ""]
    for s in shown:
        lines.append(f"--- Watch {s['watch_id']} ---")
        lines.append(f"type: {s['type']}")
        if s["type"] == "request":
            lines.append(f"url: {limits.clip(s['url'], limits.URL_CHARS)}")
            lines.append(f"method: {s['method']}")
            lines.append(
                f"headers: {limits.clip(_json.dumps(s['headers'], ensure_ascii=False), limits.HEADER_CHARS)}"
            )
        else:
            lines.append(f"url: {limits.clip(s['url'], limits.URL_CHARS)}")
            lines.append(f"line: {s['line']}")
            if s.get("source"):
                lines.append(f"source: {limits.clip(s['source'], 200)}")
            lines.append(
                f"variables: {limits.clip(_json.dumps(s.get('variables', {}), ensure_ascii=False), 400)}"
            )
            for frame in s.get("call_stack", [])[:3]:
                lines.append(f"  at {limits.clip(frame, 200)}")
        lines.append("")
    if total > len(shown):
        lines.append(
            f"…(共采集 {total} 条 / 展示前 {len(shown)} 条。用 limit={total} 看全部；"
            f"清理观测点用 remove='all')"
        )
    return limits.truncate_text(
        "\n".join(lines),
        hint="快照里只留了摘要；对应请求的完整请求/响应体用 ved_inspect 看（记录都在服务端）",
    )


@state.mcp.tool()
@observation.guarded
async def ved_watch(
    observations: list | None = None,
    collect: bool = False,
    timeout: float = 15.0,
    tab: str = "",
    limit: int = 5,
    remove: str = "",
) -> str:
    """批量观测：注册请求/JS 观测点 → 触发操作 → 一次性取回快照。

    四种用法（都不传 = 列出当前观测点）：
      1. 注册：``ved_watch(observations=[{...}, {...}])`` —— 一次可打多个点
      2. 列表：``ved_watch()`` —— 看 id / 类型 / 目标 / 命中数 / 状态
      3. 收集：``ved_watch(collect=True)`` —— 等所有点命中（或超时）后返回报告
      4. 删除：``ved_watch(remove="w1,w3")``，``remove="all"`` 清空

    observation 项：
      {"type": "request", "pattern": "/api/*"}                      — 请求（glob 或 /regex/）
      {"type": "js", "url": "...app.js", "line": 147,
       "variables": ["userid", "secret"]}                          — JS 断点（line 是 **1-based**）
      可选字段：{"id": "login", "max": 1}
        id  —— 自定义 id（缺省自动分配 w1/w2…，单调递增、跨批次不重复）
        max —— 该点最多记几次命中，默认 1；**达到后自动移除该点**（0 = 不限，仍受全局上限）

    原理：JS 观测点用的是 CDP ``Debugger.setBreakpointByUrl`` —— 和人工断点同一个接口，
    区别只在命中后自动读值并 resume，不打断页面。但也因此：断点打在热点行会反复中断，
    所以默认只取第一次（要连续观察就调大 max）。

    **先读后打**：JS 观测点要求先读过该脚本（``ved_script_source(url=...)``）。没读过会被
    拒绝并提示去读；读完之后脚本变了（页面重载/内容不同）也要重读 —— 否则等于拿旧认知
    在错误的行上设断点。请求观测点不涉及代码，没有这个要求。

    Args:
        observations: 观测点列表。
        collect: True = 等待收集并返回报告（保留观测点；清理用 remove）。
        timeout: 收集超时秒数（默认 15）。
        tab: CDP short ID（空 = 当前激活 tab）。
        limit: 报告里最多显示几条快照（默认 5）。
        remove: 要删除的观测点 id，逗号分隔；"all" 表示全部删除。

    Returns:
        注册清单 / 观测点列表 / 观测报告 / 删除结果。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.resolve_tab_id(tab) or state._browser.current_tab_id()
    engine = state._watches.get(tab_id)

    if remove:
        if engine is None:
            return "No watches registered."
        wanted = [x.strip() for x in remove.split(",") if x.strip()]
        if "all" in wanted:
            count = len(engine.watch_ids())
            await engine.clear()
            return f"Removed all watches ({count})."
        removed, missing = [], []
        for watch_id in wanted:
            (removed if await engine.remove(watch_id) else missing).append(watch_id)
        parts = [f"Removed: {', '.join(removed)}" if removed else "Removed: (none)"]
        if missing:
            parts.append(f"not found: {', '.join(missing)}")
        return "; ".join(parts)

    if observations:
        engine = await _get_watch_engine(tab_id)
        if engine is None:
            return "Error: no page available."
        registered, taken = [], set(engine.watch_ids())
        for obs in observations:
            obs_type = obs.get("type", "")
            watch_id = str(obs.get("id") or "").strip() or engine.alloc_id()
            if watch_id in taken:
                return f"Duplicate watch id: {watch_id}"
            taken.add(watch_id)
            max_hits = _max_hits(obs.get("max", 1))
            if obs_type == "request":
                pattern = obs.get("pattern", "**/*")
                await engine.add_request_watch(pattern, watch_id, max_hits)
                registered.append(f"{watch_id}(REQUEST {pattern}, max={max_hits or '∞'})")
            elif obs_type == "js":
                url = obs.get("url", "")
                line = int(obs.get("line", 0) or 0)
                if line < 1:
                    return f"JS watch '{watch_id}' needs a 1-based line number (got {line})"
                refusal = await _require_script_read(tab_id, url, line)
                if refusal:
                    return refusal
                await engine.add_js_watch(url, line, obs.get("variables", []), watch_id, max_hits)
                registered.append(f"{watch_id}(JS {url}:{line}, max={max_hits or '∞'})")
            else:
                return f"Unsupported observation type: {obs_type} (use 'request' or 'js')"
        return f"Registered {len(registered)} watches: {', '.join(registered)}"

    if collect:
        if engine is None:
            return "No watches registered."
        snapshots = await engine.wait_for_snapshots(timeout=timeout)
        return _format_watch_report(snapshots, limit)

    if engine is None:
        return "No watches registered."
    return engine.list_watches()


@state.mcp.tool()
@observation.guarded
async def ved_list_scripts(
    tab: str = "",
    offset: int = 0,
    limit: int = limits.LIST_LIMIT,
) -> str:
    """列出页面所有 JS 脚本的 URL、大小和行数。

    用于定位目标脚本后传给 ved_script_source。内联的 ``data:`` 脚本**只给摘要** ——
    页面里常有几百 KB 的 wasm/base64，整段吐出来会一次性烧掉大量上下文。

    Args:
        tab: CDP short ID（空 = 当前激活 tab）。
        offset: 从第几个脚本开始（默认 0）。
        limit: 本次返回个数（默认 30）。

    Returns:
        分页的脚本清单；页脚给出续读用的 offset。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.resolve_tab_id(tab) or state._browser.current_tab_id()
    registry = state._script_registries.get(tab_id)
    if registry is None:
        page = await state._browser.get_page_by_id(tab_id)
        if page is None:
            return "Error: no page available."
        from veddata.scripts import ScriptRegistry
        cdp = await page.context.new_cdp_session(page)
        registry = ScriptRegistry(page, cdp)
        await registry.attach(cdp)
        state._script_registries[tab_id] = registry
    await registry.seed()
    for url in list(registry._scripts):
        await registry.get_source(url)
    rows = [ln for ln in registry.list_scripts().splitlines() if ln.strip()]
    if not rows:
        return f"{state.prefix(tab_id)}\n(no scripts)"
    page, footer = limits.paginate(rows, offset, limit, unit="个脚本")
    return f"{state.prefix(tab_id)}\n" + "\n".join(page) + f"\n{footer}"


def _path_segments(query: str) -> list[str]:
    """把接口路径拆成可用于反查的片段（去协议/域名/短片段），保序去重。"""
    cleaned = query.split("?")[0]
    segments: list[str] = []
    for part in re.split(r"[/\\.:\s]+", cleaned):
        if len(part) >= 3 and not part.isdigit() and part not in segments:
            segments.append(part)
    return segments


def _related_endpoints(needles: list[str], tab_id: str, limit: int = 12) -> list[tuple[str, str, int]]:
    """已捕获请求里含这些片段的接口（路径前缀聚类的粗版），按出现次数排序。"""
    pool = state.get_pool()
    if pool is None or not needles:
        return []
    tally: dict[tuple[str, str], int] = {}
    for rec in pool.get_by_tab(tab_id):
        path = rec.get("path", "")
        if not path or not any(n in path for n in needles):
            continue
        key = (rec.get("method", ""), path)
        tally[key] = tally.get(key, 0) + int(rec.get("count", 1))
    ordered = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0][1]))
    return [(method, path, count) for (method, path), count in ordered[:limit]]


def _script_search_fallback(tab_id: str, registry, query: str) -> str:
    """零命中时的反查：按路径片段再搜脚本，并列出已捕获的相关接口。

    接口字符串常是拼接出来的（完整 URL 在源码里搜不到），片段反查才命中。
    """
    segments = _path_segments(query)
    lines = [state.prefix(tab_id), f"No matches for '{query}'."]

    if segments:
        lines.append("")
        lines.append("按路径片段再搜脚本：")
        found_any = False
        for seg in segments[:6]:
            groups = registry.search(seg)
            if not groups:
                continue
            found_any = True
            total = sum(len(g["matches"]) for g in groups)
            lines.append(f"  '{seg}' → {total} 处 / {len(groups)} 个文件")
            for g in groups[:3]:
                m = g["matches"][0]
                lines.append(f"    行 {m['line']}: {limits.clip_line(m['text'], 160)}")
                lines.append(f"      {g['url']}")
        if not found_any:
            lines.append("  (这些片段也没搜到)")

    related = _related_endpoints(segments or [query], tab_id)
    if related:
        lines.append("")
        lines.append("已捕获请求里含这些片段的接口：")
        for method, path, count in related:
            lines.append(f"  {method.ljust(6)} {path}  (x{count})")

    if not segments:
        lines.append("(查询里没有可拆的路径片段；换个单关键词试试，如 dashboard / work_list)")
    return limits.truncate_text("\n".join(lines))


@state.mcp.tool()
@observation.guarded
async def ved_search_scripts(
    query: str,
    tab: str = "",
    limit: int = 5,
    per_file: int = 5,
) -> str:
    """全局搜索：在所有已加载的 JS 源码中搜索字符串。

    结果按文件分组，显示每个文件的匹配行数（有上限，见 limit / per_file）。
    支持正则（query 以 / 开头和结尾时）。

    **零命中时会自动反查**：把 query 按路径片段拆开再搜一遍脚本，并列出已捕获请求里
    含这些片段的接口 —— 接口 URL 常是拼接出来的，整串在源码里搜不到。

    Args:
        query: 搜索字符串，或 /regex/ 形式。
        tab: CDP short ID（空 = 当前激活 tab）。
        limit: 最多显示几个文件（默认 5）。
        per_file: 每个文件最多显示几行（默认 5）。

    Returns:
        按文件分组的匹配行；页脚说明如何看到更多。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.resolve_tab_id(tab) or state._browser.current_tab_id()
    registry = state._script_registries.get(tab_id)
    if registry is None:
        return "No script registry for this tab."
    await registry.seed()
    for url in list(registry._scripts):
        await registry.get_source(url)

    regex = len(query) > 2 and query.startswith("/") and query.endswith("/")
    pattern = query[1:-1] if regex else query
    groups = registry.search(pattern, regex=regex)
    if not groups:
        return _script_search_fallback(tab_id, registry, query)
    file_cap = limits.clamp(limit, low=1, high=50, default=5)
    line_cap = limits.clamp(per_file, low=1, high=50, default=5)
    shown = groups[:file_cap]

    lines = [state.prefix(tab_id), f"Script matches for '{query}':", ""]
    for group in shown:
        matches = group["matches"]
        lines.append(f"{group['url']} ── {len(matches)} matches")
        for m in matches[:line_cap]:
            lines.append(f"  行 {m['line']}: {limits.clip_line(m['text'], 200)}")
        if len(matches) > line_cap:
            lines.append(
                f"  …(本文件显示 {line_cap} / 共 {len(matches)} 处；"
                f"用 ved_script_source(query='{query}') 看上下文)"
            )
    lines.append("")
    if len(shown) < len(groups):
        lines.append(
            f"(显示 1-{len(shown)} / 共 {len(groups)} 个文件。用 limit={len(groups)} 看全部；"
            f"per_file= 调每个文件的行数)"
        )
    else:
        lines.append(f"(共 {len(groups)} 个文件，已全部显示；per_file= 调每个文件的行数)")
    return limits.truncate_text("\n".join(lines))


@state.mcp.tool()
@observation.guarded
async def ved_script_source(
    url: str,
    query: str = "",
    context_lines: int = 3,
    start_line: int = 0,
    line_count: int = 50,
    tab: str = "",
) -> str:
    """局部查看：查看某个脚本源码，支持搜索高亮和上下文。

    url: 脚本 URL（从 ved_list_scripts 或 ved_search_scripts 获取）。
    query: 搜索字符串，匹配行会高亮（>>> 前缀）——压缩成一行的 bundle 用这个，别翻页。
    context_lines: 匹配行前后显示几行上下文。
    start_line / line_count: 按行翻页（大文件分段读；单行超过 2000 字符会被截断）。

    读到任意窗口即视为"已读该脚本"：之后才允许在它上面打 JS 观测点（ved_watch 的先读后打）。

    Args:
        url: 脚本 URL。
        query: 可选搜索字符串。
        context_lines: 匹配行上下文行数。
        start_line: 起始行（0 = 从头）。
        line_count: 每次显示行数。
        tab: CDP short ID（空 = 当前激活 tab）。

    Returns:
        源码片段。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.resolve_tab_id(tab) or state._browser.current_tab_id()
    registry = state._script_registries.get(tab_id)
    if registry is None:
        return "No script registry for this tab."
    source = await registry.get_source(url)
    if source is None:
        return f"Source not found: {url}"

    # 先读后打：读到这里就记一笔观测，之后才允许在这个脚本上打 JS 观测点
    watch_policy.ledger().observe(tab_id, url, source)

    lines = source.splitlines()
    total = len(lines)

    if query:
        import re as _re
        try:
            pat = _re.compile(query)
        except _re.error:
            pat = _re.compile(_re.escape(query))
        hit_lines = [i for i, l in enumerate(lines) if pat.search(l)]
        if not hit_lines:
            return f"No matches for '{query}' in {url}."
        out = []
        shown = set()
        cap = 10
        for i in hit_lines[:cap]:
            lo = max(0, i - context_lines)
            hi = min(total, i + context_lines + 1)
            for j in range(lo, hi):
                if j in shown:
                    continue
                shown.add(j)
                marker = ">>>" if j == i else "   "
                out.append(f"{marker} {j + 1:5d} | {limits.clip_line(lines[j], 200)}")
        tail = ""
        if len(hit_lines) > cap:
            tail = (
                f"\n…(显示前 {cap} / 共 {len(hit_lines)} 处命中。"
                f"用更精确的 query，或按 start_line 翻页看全文)"
            )
        body = f"{state.prefix(tab_id)}\n{url} ({len(hit_lines)} matches)\n" + "\n".join(out) + tail
        return limits.truncate_text(body, hint="单行过长会截断；定位内容用 query= 搜索")

    start = max(0, int(start_line or 0))
    if start >= total:
        return f"{state.prefix(tab_id)}\n{url}: start_line {start} beyond {total} lines."
    count = limits.clamp(line_count, low=1, high=2000, default=50)
    window = lines[start:start + count]
    out = [f"{start + i + 1:5d} | {limits.clip_line(line)}" for i, line in enumerate(window)]
    shown_to = start + len(window)
    if shown_to < total:
        tail = f"\n…(显示 {start + 1}-{shown_to} / 共 {total} 行。用 start_line={shown_to} 继续)"
    else:
        tail = f"\n(共 {total} 行，已到末尾)"
    body = f"{state.prefix(tab_id)}\n{url} ({total} lines)\n" + "\n".join(out) + tail
    return limits.truncate_text(body, hint="单行过长会截断；定位内容用 query= 搜索")


# ---- Phase 5: 值追踪 ----


@state.mcp.tool()
async def ved_trace_value(value: str, tab: str = "") -> str:
    """全局搜索一个值出现在哪些地方。

    搜索范围: JS 源码 → 网络请求 → DOM 内嵌 → 渲染文本 → JS 变量 → WS。
    每条匹配标注位置和上下文，支持直接设观测点。

    Args:
        value: 要追踪的值（如 "userid"）。
        tab: CDP short ID（空 = 当前激活 tab）。

    Returns:
        按来源分组的位置清单。
    """
    if not state._browser:
        return "Error: no browser session."
    tab_id = state._browser.resolve_tab_id(tab) or state._browser.current_tab_id()
    page = await state._browser.get_page_by_id(tab_id)
    if page is None:
        return "Error: no page available."
    pool = state.get_pool()
    registry = state._script_registries.get(tab_id)
    tree = state._dom_trees.get(tab_id)

    groups: list[tuple[str, list[str]]] = []

    # 1. JS 源码
    src_lines: list[str] = []
    if registry:
        await registry.seed()
        for url in list(registry._scripts):
            await registry.get_source(url)
        for group in registry.search(value):
            for m in group["matches"][:10]:
                src_lines.append(f"  源码: {group['url']}:{m['line']} → {m['text'][:150]}")
    if src_lines:
        groups.append(("源码", src_lines))

    # 2. 网络请求 + 3. 内嵌
    net_lines: list[str] = []
    emb_lines: list[str] = []
    if pool:
        for rec in pool.get_by_tab(tab_id):
            if rec.get("method") == "-":
                for field_path, val in pool._deep_search(rec.get("response_body", {}), value.lower(), ""):
                    emb_lines.append(f"  内嵌: {rec['source']} → {field_path} = {val[:120]}")
            else:
                for field_path, val in pool._deep_search(rec.get("response_body", {}), value.lower(), ""):
                    net_lines.append(f"  网络: {rec['method']} {rec['path']} → {field_path} = {val[:120]}")
    if net_lines:
        groups.append(("网络", net_lines[:20]))
    if emb_lines:
        groups.append(("内嵌", emb_lines[:20]))

    # 4. 渲染文本
    try:
        found = await page.evaluate(
            "(v) => (document.body.innerText || '').includes(v)", value
        )
        groups.append(("渲染文本", [f"  渲染文本: {'包含' if found else '不包含'} '{value}'"]))
    except Exception:
        pass

    # 5. window 全局变量
    var_lines: list[str] = []
    try:
        keys = await page.evaluate(
            "Object.keys(window).filter(k => k.startsWith('__')).slice(0, 50)"
        ) or []
        for k in keys:
            try:
                s = await page.evaluate(
                    "(k) => { const v = window[k]; return (typeof v === 'object' && v !== null) "
                    "? JSON.stringify(v) : String(v); }",
                    k,
                )
            except Exception:
                continue
            if value.lower() in (s or "").lower():
                var_lines.append(f"  变量: window.{k} = {str(s)[:200]}")
                if len(var_lines) >= 10:
                    break
    except Exception:
        pass
    if var_lines:
        groups.append(("变量", var_lines))

    # 6. WS 历史
    ws_lines: list[str] = []
    if pool:
        for rec in pool.get_by_tab(tab_id):
            for msg in rec.get("ws_messages", []):
                if value.lower() in msg.get("data", "").lower():
                    ws_lines.append(f"  WS: {rec['source']} → {msg['data'][:150]}")
    if ws_lines:
        groups.append(("WS", ws_lines[:10]))

    if not groups:
        return f"{state.prefix(tab_id)}\nNo trace of '{value}' found."

    lines = [state.prefix(tab_id), f"Trace of '{value}':", ""]
    for name, items in groups:
        lines.append(f"=== {name} ===")
        lines.extend(items)
        lines.append("")
    return "\n".join(lines)
