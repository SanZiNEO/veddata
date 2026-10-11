"""Request executor — send HTTP requests via httpx with cookie sync."""

import json
import time
from urllib.parse import parse_qsl

import httpx

from veddata import limits

try:                                     # br / zstd 解压是可选依赖：装了才解
    import brotli as _brotli             # noqa: F401
    _HAS_BROTLI = True
except Exception:
    _HAS_BROTLI = False

try:
    import zstandard as _zstandard       # noqa: F401
    _HAS_ZSTD = True
except Exception:
    _HAS_ZSTD = False

_MISSING = object()
_MAX_ECHO_HEADERS = 60
# httpx 自己按 URL / body 计算这两个头，调用方给的一律丢弃
_MANAGED_HEADERS = ("content-length", "host")


def _parse_json_override(raw: str) -> dict | None:
    """把 JSON 字符串解析成 dict；空串 / 非法 JSON / 非对象一律返回 None。"""
    if not raw or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _apply_overrides(base: dict, override: dict) -> tuple[list[str], list[str], list[str]]:
    """就地应用覆盖：``null`` 表示**删除**该键，其余为设置/覆盖（键名大小写不敏感）。

    返回 ``(设置或覆盖的键, 实际删掉的键, null 但原本不存在的键)`` —— 供回显陈述事实。
    """
    set_keys: list[str] = []
    removed: list[str] = []
    absent: list[str] = []
    for key, value in override.items():
        existing = next((k for k in base if k.lower() == key.lower()), None)
        if value is None:
            if existing is None:
                absent.append(key)
            else:
                base.pop(existing)
                removed.append(existing)
        elif existing is not None:
            base[existing] = value
            set_keys.append(existing)
        else:
            base[key] = value
            set_keys.append(key)
    return set_keys, removed, absent


def _ci_key(headers: dict, name: str) -> str | None:
    """大小写不敏感地找同名的头，返回它在 dict 里的**原始键名**（没有则 None）。"""
    lowered = name.lower()
    for key in headers:
        if key.lower() == lowered:
            return key
    return None


async def exec_request(
    record: dict,
    override_params: str = "",
    override_body: str = "",
    override_headers: str = "",
    tab_id: str = "",
    raw: bool = False,
) -> str:
    """Execute an HTTP request against a record or custom URL.

    Args:
        record: Dict with at least 'url' and 'method'. Optionally headers/params/body.
        override_params: JSON string of params to set; a ``null`` value deletes the key.
        override_body: JSON string of body to replace the captured one.
        override_headers: JSON string of headers to set; a ``null`` value deletes the key.
        tab_id: CDP tab ID for cookie sync.
        raw: 原样发出 —— 不继承捕获记录的请求头/参数/body，也不注入 cookie 与 XSRF，
            只发调用方给的东西。

    Returns:
        Formatted response string, including the request that was actually sent.
    """
    from veddata import state

    raw_url = record.get("url", "")
    url, _, query = raw_url.partition("?")
    method = record.get("method", "GET")

    parsed_headers = _parse_json_override(override_headers) or {}
    parsed_params = _parse_json_override(override_params) or {}

    origin: dict[str, str] = {}
    dropped_capture: list[str] = []

    if raw:
        # 原样发出：捕获记录只贡献 method；URL（含查询串）原封不动
        url = raw_url
        req_headers: dict = {}
        req_params: dict = {}
    else:
        # 过滤 HTTP/2 伪头（:authority 等）：httpx 拒收，历史记录里可能还留着
        req_headers = {
            k: v for k, v in (record.get("request_headers") or {}).items() if not k.startswith(":")
        }
        req_params = dict(record.get("request_params") or {})
        # 手工 url 模式没有 request_params，查询串只在 URL 里 —— 补回参数表
        for key, value in parse_qsl(query, keep_blank_values=True):
            req_params.setdefault(key, value)
        for key in list(req_headers):
            origin[key] = "kept"
        # 捕获到的 cookie 是当时那一刻的快照，默认用浏览器实时 cookie 覆盖
        captured_cookie = _ci_key(req_headers, "cookie")
        if captured_cookie is not None:
            req_headers.pop(captured_cookie)
            dropped_capture.append(f"{captured_cookie} (captured)")

    set_h, removed_h, absent_h = _apply_overrides(req_headers, parsed_headers)
    set_p, removed_p, absent_p = _apply_overrides(req_params, parsed_params)
    for key in set_h:
        origin[key] = "override"

    req_body = None if raw else record.get("request_body")
    if override_body:
        parsed_body = _parse_json_override(override_body)
        if parsed_body:
            req_body = parsed_body
    if method.upper() == "GET" and override_body:
        method = "POST"

    # Cookie sync from the browser tab + XSRF-TOKEN injection
    if not raw and tab_id and state._browser:
        try:
            page = await state._browser.get_page_by_id(tab_id)
            if page:
                cookies = await page.context.cookies(urls=[url])
                if cookies and _ci_key(req_headers, "cookie") is None:
                    req_headers["Cookie"] = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
                    origin["Cookie"] = "injected: browser cookie"
                xsrf = next((c["value"] for c in cookies if c["name"] == "XSRF-TOKEN"), "")
                if xsrf and _ci_key(req_headers, "x-xsrf-token") is None:
                    req_headers["X-XSRF-TOKEN"] = xsrf
                    origin["X-XSRF-TOKEN"] = "injected: XSRF-TOKEN cookie"
        except Exception:
            pass

    managed = [k for k in req_headers if k.lower() in _MANAGED_HEADERS]
    extra_headers = {k: v for k, v in req_headers.items() if k.lower() not in _MANAGED_HEADERS}
    # 空 dict 会清掉 URL 自带的查询串（httpx 用 params 重建 query）—— 没参数就传 None
    params_arg = req_params or None

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            if method.upper() == "GET":
                resp = await client.get(url, params=params_arg, headers=extra_headers)
            elif method.upper() == "POST":
                if isinstance(req_body, dict):
                    resp = await client.post(url, json=req_body, params=params_arg, headers=extra_headers)
                elif isinstance(req_body, str):
                    resp = await client.post(url, data=req_body, params=params_arg, headers=extra_headers)
                else:
                    resp = await client.post(url, params=params_arg, headers=extra_headers)
            else:
                resp = await client.request(
                    method.upper(),
                    url,
                    params=params_arg,
                    json=req_body if isinstance(req_body, dict) else None,
                    data=req_body if isinstance(req_body, str) else None,
                    headers=extra_headers,
                )
        elapsed_ms = (time.perf_counter() - t0) * 1000
    except Exception as e:
        return f"Request failed: {e}"

    tab_short = tab_id[:8] if tab_id else "?"
    status_code = resp.status_code
    final_url = str(httpx.URL(url, params=req_params)) if req_params else url

    lines = [f"[{tab_short}] {url}"]
    lines.append(f"Status: {status_code}  |  Time: {elapsed_ms:.0f}ms")
    lines.append("")
    lines.append("=== Request (actual sent) ===")
    lines.append(f"{method.upper()} {final_url}")
    lines.append(f"Headers ({len(extra_headers)}):")
    for k, v in list(extra_headers.items())[:_MAX_ECHO_HEADERS]:
        tag = origin.get(k, "")
        suffix = f"   [{tag}]" if tag else ""
        lines.append(f"  {k}: {limits.clip(v, limits.HEADER_CHARS)}{suffix}")
    if len(extra_headers) > _MAX_ECHO_HEADERS:
        lines.append(f"  ... 共 {len(extra_headers)} 个请求头，只列前 {_MAX_ECHO_HEADERS} 个")
    if req_params:
        lines.append(f"Params ({len(req_params)}): {json.dumps(req_params, ensure_ascii=False)}")
    if req_body:
        lines.append(f"Body: {json.dumps(req_body, ensure_ascii=False)}")
    notes = []
    if removed_h or removed_p:
        notes.append(
            "removed by null: "
            + json.dumps({"params": removed_p, "headers": removed_h}, ensure_ascii=False)
        )
    if absent_h or absent_p:
        notes.append(
            "null for absent key: "
            + json.dumps({"params": absent_p, "headers": absent_h}, ensure_ascii=False)
        )
    if dropped_capture:
        notes.append("not sent (用浏览器实时 cookie 覆盖): " + ", ".join(dropped_capture))
    if managed:
        notes.append("not sent (httpx 自行计算): " + ", ".join(managed))
    if raw:
        notes.append("raw=true: 不继承捕获记录的头/参数/body，不注入 cookie 与 XSRF")
    lines.extend(notes)
    lines.append("")
    lines.append("=== Response Headers ===")
    for k, v in dict(resp.headers).items():
        lines.append(f"  {k}: {v}")
    lines.append("")
    lines.append("=== Response Body (first 3000 chars) ===")
    body_text = resp.text
    if len(body_text) > 3000:
        body_text = body_text[:3000] + "\n... (truncated)"
    lines.append(body_text)

    encoding = resp.headers.get("content-encoding", "").lower()
    missing = []
    if "br" in encoding and not _HAS_BROTLI:
        missing.append("br")
    if "zstd" in encoding and not _HAS_ZSTD:
        missing.append("zstd")
    if missing:
        lines.append(
            f"({', '.join(missing)} 压缩但本机未安装对应解码器，上面是未解压的原始字节)"
        )
    return "\n".join(lines)
