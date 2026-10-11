"""requester.py：覆盖语义（null=删除）、实际请求回显、raw 原样模式、响应解压。

用本地 fixture HTTP 服务当"目标站点"，直接断言**服务端真实收到了什么** ——
这样"调用方给的 cookie 有没有真的发出去"这类结论不靠工具自己的回显自证。
"""

from __future__ import annotations

import asyncio
import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from veddata import requester
from veddata.requester import _apply_overrides, _parse_json_override, exec_request

LAST: dict = {}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):        # 测试里不要打访问日志
        pass

    def _record(self, body: bytes = b""):
        parsed = urlparse(self.path)
        LAST.clear()
        LAST.update({
            "path": parsed.path,
            "query": parse_qs(parsed.query),
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })

    def _send(self, body: bytes, encoding: str = ""):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._record()
        path = urlparse(self.path).path
        if path == "/br":
            import brotli
            self._send(brotli.compress(json.dumps({"ok": True, "msg": "解压正确"}, ensure_ascii=False).encode()), "br")
            return
        if path == "/gzip":
            self._send(gzip.compress(json.dumps({"ok": True}).encode()), "gzip")
            return
        payload = json.dumps({"query": LAST["query"], "headers": LAST["headers"]}, ensure_ascii=False)
        self._send(payload.encode())

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        self._record(body)
        payload = json.dumps({"query": LAST["query"], "body": body.decode("utf-8", "replace")})
        self._send(payload.encode())


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture(autouse=True)
def _no_browser():
    from veddata import state
    saved = state._browser
    state._browser = None                # 没有浏览器 → 不注入 cookie，断言的就是调用方给的东西
    yield
    state._browser = saved


# ---- 纯逻辑 ---------------------------------------------------------------

def test_parse_override_rejects_non_dict():
    assert _parse_json_override("") is None
    assert _parse_json_override("   ") is None
    assert _parse_json_override("{bad json") is None
    assert _parse_json_override("[1,2]") is None
    assert _parse_json_override('{"a":1}') == {"a": 1}


def test_apply_overrides_null_deletes_and_is_case_insensitive():
    base = {"Accept": "application/json", "X-Keep": "1"}
    set_keys, removed, absent = _apply_overrides(base, {"accept": "text/html", "X-Keep": None, "X-Gone": None})
    assert base == {"Accept": "text/html"}
    assert set_keys == ["Accept"] and removed == ["X-Keep"] and absent == ["X-Gone"]


# ---- 端到端：真实发出的请求 -----------------------------------------------

def test_null_deletes_params_and_headers(server):
    record = {
        "url": f"{server}/echo",
        "method": "GET",
        "request_headers": {"Accept": "application/json", "X-Keep": "1", "Cookie": "stale=1"},
        "request_params": {"__NS_sig3": "sig", "count": "10"},
    }
    out = asyncio.run(exec_request(
        record,
        override_params='{"__NS_sig3": null, "count": "100"}',
        override_headers='{"X-Keep": null, "X-New": "2"}',
    ))

    assert LAST["query"] == {"count": ["100"]}, "null 必须真删掉参数（不是合并）"
    assert "x-keep" not in LAST["headers"], "null 必须真删掉请求头"
    assert LAST["headers"]["x-new"] == "2"
    assert LAST["headers"]["accept"] == "application/json", "未覆盖的保留"
    assert "cookie" not in LAST["headers"], "捕获记录里的陈旧 cookie 不该发出去"

    assert "=== Request (actual sent) ===" in out
    assert "removed by null" in out and "__NS_sig3" in out
    assert "not sent (用浏览器实时 cookie 覆盖)" in out


def test_caller_cookie_is_actually_sent(server):
    """反馈里的假阳性根因：调用方给的 cookie 曾被静默丢弃，改用浏览器 cookie。"""
    record = {"url": f"{server}/echo", "method": "GET",
              "request_headers": {"Cookie": "stale=1"}, "request_params": {}}
    out = asyncio.run(exec_request(record, override_headers='{"cookie": "sessionid=garbage_value_12345"}'))

    assert LAST["headers"].get("cookie") == "sessionid=garbage_value_12345"
    assert "stale=1" not in LAST["headers"].get("cookie", "")
    assert "cookie: sessionid=garbage_value_12345" in out


def test_raw_mode_sends_only_what_caller_gives(server):
    record = {"url": f"{server}/echo", "method": "GET",
              "request_headers": {"X-Captured": "1", "Cookie": "stale=1"},
              "request_params": {"page": "1"}}
    out = asyncio.run(exec_request(record, override_headers='{"cookie": "sessionid=only"}', raw=True))

    assert LAST["headers"].get("cookie") == "sessionid=only"
    assert "x-captured" not in LAST["headers"], "raw 不继承捕获记录的请求头"
    assert LAST["query"] == {}, "raw 不继承捕获记录的参数"
    assert "raw=true" in out


def test_raw_mode_without_headers_sends_no_cookie(server):
    """原样发出 + 不给任何头 = 裸请求（用来验证"到底哪些东西是必需的"）。"""
    record = {"url": f"{server}/echo", "method": "GET",
              "request_headers": {"Cookie": "stale=1"}, "request_params": {"page": "1"}}
    asyncio.run(exec_request(record, raw=True))
    assert "cookie" not in LAST["headers"]


def test_body_override_switches_get_to_post(server):
    record = {"url": f"{server}/echo", "method": "GET", "request_headers": {}, "request_params": {}}
    asyncio.run(exec_request(record, override_body='{"page": 2}'))
    assert LAST["path"] == "/echo" and json.loads(LAST["body"]) == {"page": 2}


def test_manual_url_query_is_preserved(server):
    asyncio.run(exec_request({"url": f"{server}/echo?a=1&b=2", "method": "GET"}))
    assert LAST["query"] == {"a": ["1"], "b": ["2"]}


def test_raw_keeps_url_verbatim(server):
    asyncio.run(exec_request({"url": f"{server}/echo?a=1", "method": "GET"}, raw=True))
    assert LAST["query"] == {"a": ["1"]}


# ---- 响应解压 -------------------------------------------------------------

def test_br_response_is_decompressed(server):
    out = asyncio.run(exec_request({"url": f"{server}/br", "method": "GET"}))
    assert "解压正确" in out
    assert "未安装对应解码器" not in out


def test_gzip_response_is_decompressed(server):
    out = asyncio.run(exec_request({"url": f"{server}/gzip", "method": "GET"}))
    assert '"ok": true' in out


def test_missing_decoder_is_stated_as_fact(server, monkeypatch):
    monkeypatch.setattr(requester, "_HAS_BROTLI", False)
    out = asyncio.run(exec_request({"url": f"{server}/br", "method": "GET"}))
    assert "br 压缩但本机未安装对应解码器" in out
