"""Act tools — page interaction: input/scroll/click/select chain, login."""

import asyncio
import difflib

from veddata import gate, observation, state
from veddata.tool_report import ToolReport


def _is_selector(target: str) -> bool:
    """``css=`` / ``xpath=`` / ``//`` 开头 → 当选择器；其余按可见文本匹配。"""
    return target.startswith(("css=", "xpath=")) or target.startswith("//")


async def _usable(locator) -> bool:
    """locator 是否"存在且可见" —— 只用查询，不触发任何动作。"""
    try:
        if await locator.count() == 0:
            return False
        return await locator.is_visible()
    except Exception:
        return False


async def _resolve_locator(page, text, kinds):
    """按 locator 找一个可点击的元素 —— **只解析，不点击**（探测不产生副作用）。

    顺序：**选择器**（``target="css=a[href*='/download/']"`` 或 ``target="//a[...]"``）
    → placeholder（input）→ role（button/link）→ has_text 兜底。
    选择器命中就用它（精确），否则退回文本匹配。
    返回第一个"存在且可见"的 locator，找不到返回 None。
    """
    if _is_selector(text):
        locator = page.locator(text).first
        return locator if await _usable(locator) else None

    candidates = []
    if kinds in ("input,textarea",):
        candidates.append(page.get_by_placeholder(text).first)
        candidates.append(page.locator("input,textarea").filter(has_text=text).first)
    if "button" in kinds:
        candidates.append(page.get_by_role("button", name=text).first)
    if "a" in kinds:
        candidates.append(page.get_by_role("link", name=text).first)
    if "span" in kinds or kinds in ("a,button,div", "a,li,span,option"):
        candidates.append(page.get_by_text(text, exact=False).first)
    selector = kinds if isinstance(kinds, str) else ",".join(kinds)
    candidates.append(page.locator(selector).filter(has_text=text).first)

    for locator in candidates:
        if await _usable(locator):
            return locator
    return None


async def _not_found(page, verb: str, target: str) -> ToolReport:
    """未命中时陈述事实：目标是否存在于 DOM、最接近的可见文本是什么。

    这样调用方不用再去翻 DOM 树猜是哪个字写错了。
    """
    try:
        data = await page.evaluate(
            """(needle) => {
              const all = document.querySelectorAll('a,button,span,div,li,input,textarea,select');
              let exists = false;
              const texts = [];
              const seen = new Set();
              for (const el of all) {
                const t = (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')
                  ? (el.getAttribute('placeholder') || '')
                  : (el.innerText || '').trim();
                if (!t) continue;
                if (t.includes(needle)) exists = true;
                if (el.offsetParent === null || t.length > 40 || seen.has(t)) continue;
                seen.add(t);
                texts.push(t);
                if (texts.length > 400) break;
              }
              return { exists: exists, texts: texts };
            }""",
            target,
        )
    except Exception:
        data = {}

    parts = [f"{verb} '{target}' not found."]
    if (data or {}).get("exists"):
        parts.append("该文本存在于 DOM，但没有可见可点的匹配元素。")
    close = difflib.get_close_matches(target, (data or {}).get("texts") or [], n=5, cutoff=0.3)
    if close:
        parts.append(f"最接近的可见文本: {close}")
    return ToolReport(" ".join(parts), ok=False)


async def _do_input(page, value, target) -> ToolReport:
    locator = await _resolve_locator(page, target, "input,textarea")
    if locator is None:
        return await _not_found(page, "Input", target)
    try:
        await locator.fill(value)
    except Exception as e:
        return ToolReport(f"Input '{target}' failed: {e}", ok=False)
    await page.keyboard.press("Enter")
    return ToolReport(f"Input '{value}' into '{target}'")


async def _do_scroll(page, value) -> ToolReport:
    if value in (None, "bottom"):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        return ToolReport("Scrolled to bottom")
    elif value == "top":
        await page.evaluate("window.scrollTo(0, 0)")
        return ToolReport("Scrolled to top")
    elif value == "down":
        await page.evaluate("window.scrollBy(0, window.innerHeight)")
        return ToolReport("Scrolled down one viewport")
    elif value == "up":
        await page.evaluate("window.scrollBy(0, -window.innerHeight)")
        return ToolReport("Scrolled up one viewport")
    elif value and value.lstrip("-").isdigit():
        px = int(value)
        await page.evaluate(f"window.scrollBy(0, {px})")
        return ToolReport(f"Scrolled {'down' if px >= 0 else 'up'} {abs(px)}px")
    else:
        return ToolReport(f"Unsupported scroll value: '{value}'", ok=False)


async def _do_click(page, target) -> ToolReport:
    locator = await _resolve_locator(page, target, "a,button,span")
    if locator is None:
        return await _not_found(page, "Click", target)
    try:
        await locator.click(timeout=3000)
    except Exception as e:
        # 点击可能已经派发出去（例如随后的导航把执行上下文销毁了）——
        # 如实报错误原文，不要笼统说成"未命中"
        return ToolReport(f"Click '{target}' failed: {e}", ok=False)
    return ToolReport(f"Clicked '{target}'")


async def _do_select(page, value, target) -> ToolReport:
    locator = await _resolve_locator(page, target, "a,button,div")
    if locator is None:
        return await _not_found(page, "Select trigger", target)
    try:
        await locator.click(timeout=3000)
    except Exception as e:
        return ToolReport(f"Select trigger '{target}' failed: {e}", ok=False)
    await asyncio.sleep(0.3)
    opt = await _resolve_locator(page, value, "a,li,span,option")
    if opt is None:
        return await _not_found(page, "Option", value)
    try:
        await opt.click(timeout=3000)
    except Exception as e:
        return ToolReport(f"Option '{value}' failed: {e}", ok=False)
    return ToolReport(f"Selected '{value}' in '{target}'")


def _list_new_apis(before: list, pool) -> list[dict]:
    before_paths = {(r["method"], r["path"]) for r in before}
    return [r for r in pool.api_records if (r["method"], r["path"]) not in before_paths]


async def _do_action(page, pool, step) -> ToolReport:
    a = step
    action = a.get("action", "")
    value = a.get("value")
    target = a.get("target")

    before = list(pool.api_records) if pool else []
    if pool:
        pool.set_trigger_context(f"{action}:{target or ''}")

    if action == "input":
        desc = await _do_input(page, value, target)
    elif action == "scroll":
        desc = await _do_scroll(page, value)
    elif action == "click":
        desc = await _do_click(page, target)
    elif action == "select":
        desc = await _do_select(page, value, target)
    else:
        detail = f"Unsupported action: {action}"
        return ToolReport(
            f"  [{action}] {detail} → +0 new APIs",
            detail=detail,
            ok=False,
        )

    await page.wait_for_timeout(1500)
    new_apis = _list_new_apis(before, pool) if pool else []
    lines = [f"  [{action}] {desc} → +{len(new_apis)} new APIs"]
    for api in new_apis[:6]:
        lines.append(f"    {api['method'].ljust(6)} {api['path']}")
    if len(new_apis) > 6:
        lines.append(f"    ... and {len(new_apis) - 6} more")
    return desc.with_text("\n".join(lines))


@state.mcp.tool()
@observation.guarded
async def ved_act(
    action: str = "",
    value: str | None = None,
    target: str | None = None,
    actions: list | None = None,
    force: bool = False,
) -> str:
    """Execute actions on the page: input, scroll, click, or select.

    Two modes:
    1. Single step: ved_act("scroll", "bottom")
       ved_act("input", "python教程", target="搜索")
       ved_act("click", target="下一页")
       ved_act("select", "最多播放", target="综合排序")
       ved_act("click", target="css=a[href*='/download/']")     ← target 也接受选择器
       ved_act("click", target="//a[contains(@href,'/download/')]")

    2. Chain: ved_act(actions=[
         {"action": "input", "value": "python教程", "target": "搜索"},
         {"action": "scroll", "value": "bottom"},
         {"action": "click", "target": "最多播放"},
       ])

    Each step reports new API method + path inline so AI sees them immediately.
    未命中时给出最接近的可见文本；点击失败时给出错误原文（不再一律说成 not found）。

    Args:
        action: "input", "scroll", "click", or "select" (single mode).
        value: Text input or scroll target (bottom/top/down/up/px).
        target: Visible text of the target element.
        actions: List of action dicts for chain mode.
        force: true 时跳过"状态已变化"的准入检查 —— 先重新建档，再执行本次动作。
            页面自行跳转（SPA 路由变化）后不必再手动调 ved_status。

    Returns:
        Status with new API counts and paths per step.
    """
    if not state._browser:
        return ToolReport("Error: no browser session.", ok=False)

    page = await state._browser.get_current_page()
    if page is None:
        return ToolReport("Error: no page available.", ok=False)
    tab_id = state._browser.current_tab_id()
    pool = state.get_pool()

    if actions:
        report_lines = [f"{state.prefix(tab_id)}", f"Action chain ({len(actions)} steps):\n"]
        first_failure = None
        for index, step in enumerate(actions, start=1):
            result = await _do_action(page, pool, step)
            report_lines.append(result)
            if first_failure is None and not result.ok:
                first_failure = f"step {index} failed: {result.detail}"
        report = ToolReport(
            "\n".join(report_lines),
            detail=first_failure or f"{len(actions)} actions succeeded",
            ok=first_failure is None,
        )
        return await _finish(page, tab_id, report)

    step = {"action": action}
    if value is not None:
        step["value"] = value
    if target is not None:
        step["target"] = target
    prefix = state.prefix(tab_id)
    result = await _do_action(page, pool, step)
    return await _finish(page, tab_id, result.with_text(f"{prefix}\n\n{result}"))


async def _finish(page, tab_id: str, report: ToolReport) -> ToolReport:
    """动作收尾：先看有没有撞上人机门，再把状态账本推到当前版本。

    撞上人机门（登录 / 验证 / 风控）**不重试、不等待** —— 把话说明白交给用户，
    用户处理完让 AI 继续（协作协议见 gate.py）。
    """
    block = await gate.detect_async(page, tab_id)
    observation.observe()            # 我们自己发起的动作：返回的就是最新状态
    if block is not None and block.hard:
        return report.with_text(gate.format_gate(block, state.prefix(tab_id)))
    if block is not None:
        return report.with_text(f"{gate.format_gate(block, state.prefix(tab_id))}\n\n{report}")
    return report
