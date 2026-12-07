"""chain.py 核心逻辑测试（不需要浏览器：工具调用用注入的假 caller）。"""

from __future__ import annotations

import asyncio
import time

import pytest

from veddata import observation, state
from veddata.tool_report import ToolReport
from veddata.tools import chain as core


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch):
    observation.reset()
    monkeypatch.setattr(state, "_browser", None, raising=False)
    monkeypatch.setattr(state, "_api_pool", None, raising=False)
    observation.observe()      # 默认当作已建档；要测 stale 的用例自己 mark_dirty
    yield
    observation.reset()


class FakeBrowser:
    def __init__(self) -> None:
        self.tab_id = "TAB00001"

    def current_tab_id(self) -> str:
        return self.tab_id

    async def get_current_page(self):
        return None                      # → 跳过人机门检测（本测试不涉及）


class FakePool:
    def __init__(self) -> None:
        self.records: list[dict] = []

    def get_by_tab(self, tab_id: str) -> list[dict]:
        return list(self.records)

    def add(self, url: str) -> None:
        path = url.split("?", 1)[0]
        for record in self.records:
            if record["path"] == path:
                record["count"] += 1
                record["response_url"] = url
                return
        self.records.append({"id": len(self.records) + 1, "url": url, "path": path,
                             "count": 1, "method": "GET"})


def install_browser(pool: FakePool) -> None:
    state._browser = FakeBrowser()
    state.set_pool(pool)


def test_expand_keeps_order_and_expands_repeat():
    steps = [
        {"tool": "ved_open"},
        {"tool": "ved_act", "args": {"action": "click", "target": "下一页"}},
        {"wait": {"ms": 10}},
        {"repeat": {"times": 2, "steps": [{"tool": "ved_apis"}]}},
    ]
    flat = core.expand(steps)
    assert [s.get("tool") or "wait" for s in flat] == ["ved_open", "ved_act", "wait", "ved_apis", "ved_apis"]
    assert flat[3]["_round"] == 1 and flat[4]["_round"] == 2


def test_expand_rejects_disallowed_tools_and_nested_repeat():
    for bad in ({"tool": "ved_close"}, {"tool": "ved_chain"}, {"tool": "rm -rf"}):
        with pytest.raises(core.ChainError):
            core.expand([bad])
    with pytest.raises(core.ChainError):
        core.expand([{"repeat": {"times": 1, "steps": [{"repeat": {"times": 1, "steps": []}}]}}])


def test_run_calls_tools_in_order_and_reports():
    calls: list[str] = []

    async def caller(name, **kwargs):
        calls.append(name)
        return f"{name} ok"

    record = asyncio.run(core.run([{"tool": "ved_open"},
                                  {"tool": "ved_apis"},
                                  {"tool": "ved_act", "args": {"action": "click"}}],
                                  caller=caller))
    assert calls == ["ved_open", "ved_apis", "ved_act"]
    assert record.done and len(record.results) == 3
    assert "chain " + record.id in core.render(record)


def test_step_delay_is_honoured():
    async def caller(name, **kwargs):
        return "ok"

    started = time.time()
    asyncio.run(core.run([{"tool": "ved_open"}, {"tool": "ved_open"}],
                         step_delay_ms=200, caller=caller))
    assert time.time() - started >= 0.2


def test_wait_ms():
    async def caller(name, **kwargs):
        return "ok"

    started = time.time()
    asyncio.run(core.run([{"wait": {"ms": 150}}], caller=caller))
    assert time.time() - started >= 0.15


@pytest.mark.parametrize(("wait", "detail"), [({}, "nothing to wait for"),
                                              ({"element": "button"}, "no page to wait on")])
def test_wait_that_cannot_execute_is_a_failure(wait, detail):
    record = asyncio.run(core.run([{"wait": wait}]))
    assert not record.done and record.stop_index == 1
    assert not record.results[0].ok and record.results[0].detail == detail


def test_failure_stops_and_offers_resume():
    async def caller(name, **kwargs):
        if name == "ved_act":
            raise RuntimeError("boom")
        return "ok"

    record = asyncio.run(core.run([{"tool": "ved_open"}, {"tool": "ved_act"}], caller=caller))
    assert not record.done and record.stop_index == 2
    report = core.render(record)
    assert "stopped at step 2" in report
    assert "resume" not in report and "续跑" not in report      # 只陈述事实，不给建议动作


def test_on_error_continue_keeps_going():
    async def caller(name, **kwargs):
        if name == "ved_act":
            raise RuntimeError("boom")
        return "ok"

    record = asyncio.run(core.run([{"tool": "ved_act"}, {"tool": "ved_apis"}],
                                  on_error="continue", caller=caller))
    assert [r.ok for r in record.results] == [False, True]


@pytest.mark.parametrize("on_error", ["stop", "continue"])
def test_tool_report_failure_is_used_instead_of_page_summary(on_error):
    async def caller(name, **kwargs):
        if name == "ved_act":
            return ToolReport("page facts\nClick failed", detail="Click failed", ok=False)
        return "ok"

    steps = [{"tool": "ved_act"}, {"tool": "ved_apis"}]
    record = asyncio.run(core.run(steps, on_error=on_error, caller=caller))
    assert not record.results[0].ok
    assert record.results[0].detail == "Click failed"
    assert "page facts" not in core.render(record)
    if on_error == "stop":
        assert not record.done and record.stop_index == 1
        assert len(record.results) == 1
    else:
        assert record.done and record.results[1].ok
        assert "done, 1 failed" in core.render(record)


def test_resume_retries_the_failed_step_with_its_original_number():
    async def caller(name, **kwargs):
        if name == "ved_act":
            return ToolReport("page facts", detail="Click failed", ok=False)
        return "ok"

    steps = [{"tool": "ved_open"}, {"tool": "ved_act"}, {"tool": "ved_apis"}]
    record = asyncio.run(core.run(steps, caller=caller))
    assert record.next_step() == 2

    calls = []

    async def retry(name, **kwargs):
        calls.append(name)
        return "ok"

    start = record.next_step() - 1
    asyncio.run(core.run(steps[start:], caller=retry, resume_of=record, index_offset=start))
    assert calls == ["ved_act", "ved_apis"]
    assert [result.index for result in record.results] == [1, 2, 3]
    assert all(result.ok for result in record.results)
    assert "3/3 steps (done)" in core.render(record)
    assert "stopped" not in core.render(record)


def test_guarded_tool_reports_refusal_at_its_own_step():
    observation.mark_dirty("新标签页被打开")

    @observation.guarded
    async def ved_watch():
        pytest.fail("An unobserved browser must not run the watch tool")

    steps = [{"tool": "ved_watch"}, {"tool": "ved_act"}]
    record = asyncio.run(core.run(steps, caller=lambda name: ved_watch))
    assert record.stop_index == 1 and len(record.results) == 1
    assert not record.results[0].ok
    assert "未执行" in record.results[0].detail


def test_navigation_failure_stops_before_the_next_tool():
    import veddata.server  # noqa: F401

    class BrokenPage:
        async def goto(self, *args, **kwargs):
            raise RuntimeError("target unreachable")

    class Browser(FakeBrowser):
        async def get_current_page(self):
            return BrokenPage()

    state._browser = Browser()
    steps = [{"tool": "ved_goto", "args": {"url": "http://fixture.test"}}, {"tool": "ved_apis"}]
    record = asyncio.run(core.run(steps))
    assert record.stop_index == 1 and len(record.results) == 1
    assert not record.results[0].ok
    assert record.results[0].detail == "Failed to navigate: target unreachable"


def test_diff_gives_causality_for_page_touching_steps():
    pool = FakePool()
    install_browser(pool)

    async def caller(name, **kwargs):
        if name == "ved_act":
            pool.add("https://a.com/wapi/zpgeek/search/joblist.json?page=2")
            pool.add("https://a.com/wapi/zpgeek/search/joblist.json?page=2")
            pool.add("https://a.com/wapi/zpcommon/track/report")
        return "clicked"

    record = asyncio.run(core.run([{"tool": "ved_act", "args": {"action": "click"}}], caller=caller))
    diff = record.results[0].diff
    assert diff and "+3 requests" in diff[0]
    assert "joblist ×2" in diff[0] or "joblist" in diff[0]


def test_wait_matches_repeated_requests_captured_during_the_previous_action():
    pool = FakePool()
    pool.add("https://a.com/api/items.json?page=1")
    install_browser(pool)

    async def caller(name, **kwargs):
        pool.add("https://a.com/api/items.json?page=2")
        return "clicked"

    action = {"tool": "ved_act", "args": {"action": "click", "target": "LoadMore"}}
    wait = {"wait": {"network": "*items.json?page=2", "timeout": 0.2}}
    record = asyncio.run(core.run([action, wait, action, wait], caller=caller))
    assert record.done and len(pool.records) == 1
    assert [result.ok for result in record.results] == [True, True, True, True]
    assert [record.results[i].diff for i in (0, 2)] == [["+1 requests: items.json"]] * 2
    assert all("matched https://a.com/api/items.json?page=2" == record.results[i].detail for i in (1, 3))


def test_wait_ms_keeps_the_action_checkpoint_for_a_following_network_wait():
    pool = FakePool()
    install_browser(pool)

    async def caller(name, **kwargs):
        pool.add("https://a.com/api/items.json")
        return "clicked"

    steps = [{"tool": "ved_act"}, {"wait": {"ms": 1}},
             {"wait": {"network": "*items.json", "timeout": 0.2}}]
    record = asyncio.run(core.run(steps, caller=caller))
    assert record.done and all(result.ok for result in record.results)


def test_network_wait_without_an_action_ignores_historical_captures():
    pool = FakePool()
    pool.add("https://a.com/api/items.json?page=2")
    install_browser(pool)
    record = asyncio.run(core.run([{"wait": {"network": "*items.json*", "timeout": 0.01}}]))
    assert not record.done and not record.results[0].ok
    assert "timeout waiting" in record.results[0].detail


def test_out_of_band_change_stops_the_chain():
    install_browser(FakePool())
    observation.observe()
    observation.mark_dirty("页面跳转 → https://x/verify")

    async def caller(name, **kwargs):
        return "ok"

    record = asyncio.run(core.run([{"tool": "ved_act", "args": {"action": "click"}}], caller=caller))
    assert not record.done and "outside the chain" in record.stop_reason


def test_max_steps_guard():
    too_many = [{"tool": "ved_apis"}] * 31
    with pytest.raises(core.ChainError):
        asyncio.run(core.run(too_many, caller=lambda *a, **k: None))


def test_resume_from_step_continues_numbering():
    calls: list[str] = []

    async def caller(name, **kwargs):
        calls.append(name)
        return "ok"

    steps = [{"tool": "ved_open"}, {"tool": "ved_apis"}, {"tool": "ved_tabs"}]
    record = asyncio.run(core.run(steps, caller=caller))
    resumed = asyncio.run(core.run(steps[2:], caller=caller, resume_of=record))
    assert calls == ["ved_open", "ved_apis", "ved_tabs", "ved_tabs"]
    assert [r.index for r in resumed.results] == [1, 2, 3, 4]
    assert resumed.done
