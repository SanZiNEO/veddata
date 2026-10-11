"""ved_search_scripts 的零命中反查：路径片段 + 已捕获相关接口（不需要浏览器）。"""

from __future__ import annotations

import veddata.server                                                              # noqa: F401  注册工具（设置 state.mcp）
from veddata import state
from veddata.scripts import ScriptRegistry
from veddata.tools.discover import _path_segments, _related_endpoints, _script_search_fallback

CONCATENATED = 'fetch("/janus/douyin/creator/data/" + name, {method: "GET"})'


def test_path_segments_drops_short_numeric_and_dupes():
    segs = _path_segments("https://x.com/janus/douyin/creator/data/work_list?a=1")
    assert segs == ["https", "com", "janus", "douyin", "creator", "data", "work_list"]


def test_registry_search_is_plain_substring():
    registry = ScriptRegistry(None)
    registry._sources = {"app.js": CONCATENATED}
    assert registry.search("janus/douyin/creator/data/work_list") == []      # 拼接的整串搜不到
    assert registry.search("janus/douyin/creator/data")                     # 片段能搜到


def test_fallback_searches_by_segment():
    registry = ScriptRegistry(None)
    registry._sources = {"app.js": CONCATENATED}
    out = _script_search_fallback("t1", registry, "janus/douyin/creator/data/work_list")
    assert "No matches" in out
    assert "按路径片段再搜脚本" in out
    assert "'janus'" in out
    assert "app.js" in out


def test_fallback_says_so_when_no_segment_matches():
    registry = ScriptRegistry(None)
    registry._sources = {"app.js": CONCATENATED}
    out = _script_search_fallback("t1", registry, "totally/absent/path/here")
    assert "这些片段也没搜到" in out


class _FakePool:
    def __init__(self, records):
        self._records = records

    def get_by_tab(self, tab_id):
        return self._records


def test_related_endpoints_clusters_by_segment(monkeypatch):
    pool = _FakePool([
        {"method": "GET", "path": "/janus/douyin/creator/data/work_list", "count": 3},
        {"method": "GET", "path": "/janus/douyin/creator/data/fans", "count": 1},
        {"method": "GET", "path": "/unrelated/thing", "count": 9},
    ])
    monkeypatch.setattr(state, "get_pool", lambda: pool)
    out = _related_endpoints(["janus"], "t1")
    assert [path for _, path, _ in out] == [
        "/janus/douyin/creator/data/work_list",
        "/janus/douyin/creator/data/fans",
    ]
    assert out[0][2] == 3            # count 累计


def test_related_endpoints_without_pool_is_empty(monkeypatch):
    monkeypatch.setattr(state, "get_pool", lambda: None)
    assert _related_endpoints(["janus"], "t1") == []
