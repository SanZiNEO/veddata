"""act.py：target 的选择器支持 + "定位不点击"（不需要浏览器）。

背景 1：只能按可见文本定位时，"点那个下载链接"点不准 —— svgrepo 那次点到了外层
（报 Clicked 但 Downloads 里没文件）。所以 target 支持 css= / xpath= / // 前缀。

背景 2：旧实现"边探测边点击"：探测候选元素时就真的点了，探测失败也可能已经把
点击派发出去（现象是"报 not found，但动作实际生效"）。现在解析与点击分离 ——
探测只用 count() / is_visible()，副作用只在真正点击那一次发生。
"""

from __future__ import annotations

import asyncio

import veddata.server                                                              # noqa: F401  注册工具（设置 state.mcp）
from veddata.tools import act as act_mod


def test_is_selector():
    assert act_mod._is_selector("css=a[href*='/download/']")
    assert act_mod._is_selector("xpath=//a[@id='x']")
    assert act_mod._is_selector("//a[contains(@href,'/download/')]")
    assert not act_mod._is_selector("Download SVG Vector")
    assert not act_mod._is_selector("下一页")


class FakeLocator:
    def __init__(self, count: int = 1, visible: bool = True, click_error: Exception | None = None) -> None:
        self._count = count
        self._visible = visible
        self._click_error = click_error
        self.clicked = 0
        self.filled: str | None = None

    @property
    def first(self):
        return self

    async def count(self):
        return self._count

    async def is_visible(self):
        return self._visible

    async def click(self, timeout=None):
        self.clicked += 1
        if self._click_error:
            raise self._click_error

    async def fill(self, value):
        self.filled = value

    def filter(self, **kwargs):
        return self


class FakePage:
    def __init__(self, locator: FakeLocator | None = None) -> None:
        self.locator_used: list[str] = []
        self._locator = locator or FakeLocator()
        self.texts: list[str] = []
        self.exists = False

    def locator(self, selector):
        self.locator_used.append(selector)
        return self._locator

    def get_by_placeholder(self, text):
        return FakeLocator(count=0)

    def get_by_role(self, role, name=None):
        return FakeLocator(count=0)

    def get_by_text(self, text, exact=False):
        return FakeLocator(count=0)

    async def evaluate(self, script, arg=None):
        return {"exists": self.exists, "texts": self.texts}

    class _Keyboard:
        async def press(self, key):
            pass

    keyboard = _Keyboard()


def test_selector_target_uses_locator_without_clicking():
    page = FakePage()
    found = asyncio.run(act_mod._resolve_locator(page, "css=a[href*='/download/']", "a,button,span"))
    assert found is not None
    assert page.locator_used == ["css=a[href*='/download/']"]
    assert page._locator.clicked == 0, "解析阶段绝不能产生点击副作用"


def test_xpath_target_uses_locator():
    page = FakePage()
    asyncio.run(act_mod._resolve_locator(page, "//a[contains(@href,'/download/')]", "a,button,span"))
    assert page.locator_used == ["//a[contains(@href,'/download/')]"]
    assert page._locator.clicked == 0


def test_selector_no_match_returns_none():
    page = FakePage(FakeLocator(count=0))
    assert asyncio.run(act_mod._resolve_locator(page, "css=a[href*='/nope/']", "a,button,span")) is None


def test_invisible_match_is_not_resolved():
    page = FakePage(FakeLocator(visible=False))
    assert asyncio.run(act_mod._resolve_locator(page, "css=.hidden", "a,button,span")) is None


def test_plain_text_still_uses_text_matching():
    """不带前缀的目标仍然走文本匹配（保持原行为）。"""
    class TextPage(FakePage):
        def get_by_role(self, role, name=None):
            return FakeLocator()

        def get_by_text(self, text, exact=False):
            return FakeLocator()

    page = TextPage()
    found = asyncio.run(act_mod._resolve_locator(page, "下一页", "a,button,span"))
    assert found is not None
    assert all(not s.startswith(("css=", "//", "xpath=")) for s in page.locator_used)   # 没走选择器分支


def test_click_happens_exactly_once():
    page = FakePage()
    out = asyncio.run(act_mod._do_click(page, "css=.x"))
    assert out == "Clicked 'css=.x'"
    assert out.ok
    assert page._locator.clicked == 1


def test_click_failure_reports_error_verbatim():
    """点击已派发但随后失败时给出错误原文 —— 不能笼统说成 not found。"""
    page = FakePage(FakeLocator(click_error=RuntimeError("Execution context was destroyed")))
    out = asyncio.run(act_mod._do_click(page, "css=.x"))
    assert "Execution context was destroyed" in out
    assert "not found" not in out
    assert not out.ok


def test_not_found_lists_nearest_visible_text():
    page = FakePage(FakeLocator(count=0))
    page.texts = ["查看数据报表", "下载", "下一页"]
    out = asyncio.run(act_mod._do_click(page, "查看数据"))
    assert "not found" in out
    assert "查看数据报表" in out
    assert not out.ok


def test_not_found_flags_present_but_unclickable_text():
    page = FakePage(FakeLocator(count=0))
    page.exists = True
    out = asyncio.run(act_mod._do_click(page, "查看数据"))
    assert "存在于 DOM" in out
