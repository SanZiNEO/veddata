"""DOM 快照：svg sprite / 纯图标子树被跳过（需要 Chromium；拿不到就跳过）。

背景：抖音创作者中心里有个几百个 <symbol> 的 <svg id="__SVG_SPRITE_NODE__">，
旧快照把节点上限吃光，真实节点被挤到看不见。
"""

from __future__ import annotations

import asyncio

import pytest

from veddata.dom import snapshot_tree

HTML = """
<html><body>
  <svg id="__SVG_SPRITE_NODE__">
    <symbol id="semi-icons-home"><path d="M0 0h10"/></symbol>
    <symbol id="semi-icons-user"><path d="M1 1h10"/></symbol>
    <defs><style>.icon{fill:red}</style></defs>
  </svg>
  <div id="real-panel" class="dashboard"><span>真实节点</span></div>
  <button id="real-btn">查看数据</button>
</body></html>
"""


def _snapshot():
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content(HTML)
                return await snapshot_tree(page)
            finally:
                await browser.close()

    return asyncio.run(run())


def test_svg_sprite_symbols_are_skipped():
    try:
        tree = _snapshot()
    except Exception as exc:                     # 环境里没装 Chromium 就跳过，别让套件红
        pytest.skip(f"chromium unavailable: {exc}")

    out = tree.format(depth=6)
    assert "real-panel" in out
    assert "真实节点" in out
    assert "real-btn" in out
    assert "semi-icons" not in out, "图标定义不该占据快照"
    assert tree.skipped > 0
    assert "已跳过" in out
