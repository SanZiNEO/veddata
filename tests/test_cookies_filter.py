"""ved_cookies 的筛选逻辑（纯函数，不需要浏览器）。"""

from __future__ import annotations

import veddata.server                                                              # noqa: F401  注册工具（设置 state.mcp）
from veddata.tools.observe import _select_cookies

COOKIES = [
    {"name": "sessionid", "value": "x" * 400},
    {"name": "sid_tt", "value": "y"},
    {"name": "ttwid", "value": "z"},
    {"name": "unrelated", "value": "w"},
]


def test_empty_spec_keeps_everything():
    picked, tokens = _select_cookies(COOKIES, "")
    assert picked == COOKIES
    assert tokens == []


def test_filter_matches_substring_case_insensitively():
    picked, tokens = _select_cookies(COOKIES, "SESSION,sid_tt")
    assert [c["name"] for c in picked] == ["sessionid", "sid_tt"]
    assert tokens == ["session", "sid_tt"]


def test_filter_without_match_returns_empty():
    picked, tokens = _select_cookies(COOKIES, "nope")
    assert picked == []
    assert tokens == ["nope"]


def test_filter_does_not_mutate_input():
    _select_cookies(COOKIES, "sessionid")
    assert len(COOKIES) == 4
