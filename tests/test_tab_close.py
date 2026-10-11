"""ved_tab_close：tabs 列表写法、最后一个标签保护、数量小结（假浏览器）。"""

from __future__ import annotations

import asyncio

import pytest

import veddata.server                                                              # noqa: F401  注册工具（设置 state.mcp）
from veddata import observation, state
from veddata.tools import navigate

IDS = ["AAAAAAAA1111", "BBBBBBBB2222", "CCCCCCCC3333"]


class FakeBrowser:
    def __init__(self, ids=None):
        self._ids = list(ids if ids is not None else IDS)
        self.closed: list[str] = []

    def tab_ids(self):
        return list(self._ids)

    def current_tab_id(self):
        return self._ids[0] if self._ids else ""

    def resolve_tab_id(self, short):
        for tid in self._ids:
            if tid.startswith(short):
                return tid
        return None

    async def close_tab(self, tid):
        if tid in self._ids:
            self._ids.remove(tid)
        self.closed.append(tid)
        return f"Tab {tid[:8]} closed."


@pytest.fixture(autouse=True)
def _fake_browser():
    saved = state._browser
    observation.reset()
    observation.observe()
    yield
    state._browser = saved


def test_tabs_list_closes_all_but_the_last():
    browser = FakeBrowser()
    state._browser = browser
    out = asyncio.run(navigate.ved_tab_close(tabs=["AAAAAAAA", "BBBBBBBB", "CCCCCCCC"]))

    assert len(browser.closed) == 2, "四个 ID 只关一个的老 bug 不能回归"
    assert "关闭 2 个，剩余 1 个标签" in out
    assert "最后一个标签" in out


def test_comma_string_and_list_are_equivalent():
    browser = FakeBrowser()
    state._browser = browser
    out = asyncio.run(navigate.ved_tab_close(tab="AAAAAAAA"))
    assert browser.closed == ["AAAAAAAA1111"]
    assert "关闭 1 个，剩余 2 个标签" in out


def test_duplicate_ids_are_closed_once():
    browser = FakeBrowser()
    state._browser = browser
    asyncio.run(navigate.ved_tab_close(tabs=["AAAAAAAA", "AAAAAAAA1111"]))
    assert browser.closed == ["AAAAAAAA1111"]


def test_unknown_id_is_reported_not_silently_ignored():
    browser = FakeBrowser()
    state._browser = browser
    out = asyncio.run(navigate.ved_tab_close(tabs=["ZZZZZZZZ"]))
    assert "not found" in out
    assert browser.closed == []


def test_closing_the_only_tab_is_refused():
    browser = FakeBrowser(["AAAAAAAA1111"])
    state._browser = browser
    out = asyncio.run(navigate.ved_tab_close(tabs=["AAAAAAAA"]))
    assert browser.closed == []
    assert "最后一个标签" in out
    assert "剩余 1 个标签" in out


def test_parse_tab_ids_merges_both_spellings():
    assert navigate._parse_tab_ids("A,B", ["C"]) == ["A", "B", "C"]
    assert navigate._parse_tab_ids("", None) == []
