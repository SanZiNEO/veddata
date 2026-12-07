# 斥候（veddata）

<!-- mcp-name: io.github.SanZiNEO/veddata -->

[![PyPI 版本](https://img.shields.io/pypi/v/veddata)](https://pypi.org/project/veddata/)
[![MIT 许可](https://img.shields.io/badge/license-MIT-blue)](https://github.com/SanZiNEO/veddata/blob/main/LICENSE)

给斥候一个网页和一段页面上看得见的内容，让 AI 查清它来自哪个请求、对应响应里的哪个字段。斥候是一个网页数据源发现 MCP 服务，可以捕获浏览器中的结构化响应、读取内嵌 JSON，并观察点击或滚动之后出现的请求。

[English](https://github.com/SanZiNEO/veddata/blob/main/README.en.md) · [官方 MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers?search=veddata)

## 快速开始

你需要 Python 3.10 或更高版本、Chrome 或 Edge，以及支持 stdio 的 MCP 客户端。推荐用 uv 提供的 `uvx` 运行发布包。 [安装 uv](https://docs.astral.sh/uv/getting-started/installation/)

如果你的客户端使用 `mcpServers` 配置，把下面的服务添加进去。

```json
{
  "mcpServers": {
    "veddata": {
      "command": "uvx",
      "args": ["veddata"]
    }
  }
}
```

如果你用 Magpie 管理 MCP，把命令填成 `uvx`、参数填成 `veddata`，再为你的 Agent 启用这项服务。也可以在终端运行 `uvx veddata --help`，检查发布包的命令入口。连接后，工具列表应能看到 `ved_open`、`ved_goto` 和 `ved_context`。

### 验证第一条数据

把这段话发给已启用 veddata 的 Agent。

```text
用 veddata 打开 https://www.bilibili.com/v/popular/all/。
从页面上选一个当前显示的 UP 主名，用这个名字反查数据来源。
告诉我命中的请求方法、接口地址和 JSON 字段路径。
```

Agent 可以先用 `ved_open` 启动浏览器，再用 `ved_goto` 打开热门页，并通过 `ved_context` 搜索页面上看到的名字。一次实测结果如下，热门列表的内容和字段索引会随页面更新。

```text
Source: [API] GET https://api.bilibili.com/x/web-interface/popular
Field:  data.list[0].owner.name
Value:  兔总裁s
```

如果你想核对列表结构，用 `ved_apis` 找到这条捕获记录的编号，再用 `ved_export` 的 `format="compact"` 查看字段摘要。这种格式会直接返回文本，可以在最小配置下使用。完成后，让 Agent 调用 `ved_close` 结束会话。

## 常用操作

| 你想做什么 | 可以调用的工具 |
| --- | --- |
| 从页面上的标题、作者名或其他内容查找来源 | `ved_context` 返回命中的值和字段路径，`ved_trace_value` 还能追踪脚本中的匹配。 |
| 查看响应结构或导出捕获结果 | `ved_apis` 列出捕获记录，`ved_inspect` 查看单条详情，`ved_export` 导出。 |
| 观察翻页、筛选或加载更多时出现的请求 | 先用 `ved_goto` 或 `ved_dom_search` 确认交互目标，再用 `ved_act` 操作。需要连续执行动作与等待时，可以用 `ved_chain`。 |
| 用监测点抓取特定请求或 JavaScript 变量 | 用 `ved_watch` 注册请求监测点。设置 JavaScript 断点前，先用 `ved_script_source` 读取对应脚本。 |
| 验证一个已捕获的请求 | 用 `ved_request` 重放请求，可在调用中调整查询参数和请求头。 |

## 配置与排查

常规浏览、查询和字段摘要可用最小配置。需要单独保留浏览器会话、截图或把原始响应写入文件时，在 MCP 启动参数中加入目录，使用绝对路径。

| 参数或环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `--profile-dir <目录>` | 用户数据目录下的 `veddata/profile` | 持久化浏览器配置和登录状态。多实例同时运行时，可为每个实例指定独立目录。 |
| `--response-dir <目录>` | 未配置 | 设置截图和文件导出的输出目录。也可以在单次调用中传 `output_dir`。 |
| `HEADLESS` | `false` | 默认打开可见浏览器窗口。设为 `true` 可无窗口运行。 |
| `BROWSER_PATH` | 自动查找 Chrome 或 Edge | 指定浏览器可执行文件的路径，或设为 `edge` 来选用 Edge。 |
| `BROWSER_ADDRESS` | 未配置 | 连接已有浏览器的调试地址。 |

| 遇到的情况 | 怎么处理 |
| --- | --- |
| `ved_open` 报浏览器已关闭或无法启动 | 检查 Chrome 或 Edge 是否可用。如果已有实例占用了浏览器配置目录，给新实例指定单独的 `--profile-dir`。 |
| 页面出现登录或验证 | 在浏览器窗口里完成，再用 `ved_status` 查看当前页面。 |
| 页面跳转或打开新标签后，工具报告浏览器状态已变化 | 先用 `ved_status` 刷新状态，重新确认页面和目标元素后再操作。 |
| 截图或导出提示缺少输出目录 | 配置 `--response-dir`，或在本次调用中传入绝对路径 `output_dir`。 |

## 开发与贡献

克隆仓库后，在根目录创建开发环境、运行单元测试并构建分发包。构建产物位于 `dist/`。

```text
uv venv
uv pip install -e ".[dev]"
uv run --no-sync python -m pytest tests -q
uv build
```

如果要把源码接入 MCP 客户端，把 `command` 设为开发环境中 Python 可执行文件的绝对路径，把 `args` 设为 `["-m", "veddata.server"]`。Windows 的虚拟环境解释器在 `.venv/Scripts/python.exe`，macOS 和 Linux 的解释器在 `.venv/bin/python`。

报告问题时，可以附上复现步骤、目标页面和相关工具输出。提交改动时，从 Fork 创建分支，运行测试后打开 Pull Request。 [GitHub Issues](https://github.com/SanZiNEO/veddata/issues)

## 许可与使用条款

代码使用 MIT 许可证。 [LICENSE](https://github.com/SanZiNEO/veddata/blob/main/LICENSE)

### 免责声明

本项目仅用于学习、研究、技术交流与合法合规的自动化测试，**不得用于任何违法、侵权或违背公序良俗的用途**。使用前请完整阅读本声明；**下载、安装、运行或以任何方式使用本项目，即视为已阅读、理解并同意本声明的全部内容**。如不同意，请立即停止使用并删除本项目。

1. **合规责任由使用者自负**。使用者应自行确认并遵守：目标网站的服务条款、`robots.txt` 与使用规则；所在国家或地区的法律法规（包括但不限于网络安全、数据安全、个人信息保护、著作权、反不正当竞争、计算机信息系统相关法律）；以及任何适用的行业规范与合同约定。
2. **禁止用途**。不得用于：未经授权访问、干扰或破坏他人系统与数据；绕过技术保护措施或访问控制；大规模抓取、囤积或转售他人数据；侵犯他人知识产权、商业秘密或个人隐私；任何形式的欺诈、骚扰、垃圾信息或其他恶意行为。
3. **风险自担**。使用本项目可能导致账号被封禁、访问受限、服务中断、数据丢失或其他损失，上述风险与后果由使用者自行承担。
4. **无担保**。本项目按「原样」（AS IS）提供，作者不对其适用性、可靠性、准确性、安全性或不侵权作出任何明示或默示的担保，也不承诺任何功能可用、持续可用或不会被目标站点检测。
5. **责任限制**。在适用法律允许的最大范围内，作者与贡献者不对因使用或无法使用本项目而产生的任何直接、间接、附带、特殊、惩罚性或后果性损害（包括但不限于利润损失、数据丢失、业务中断、第三方索赔、行政处罚或法律责任）承担任何责任。
6. **不构成法律意见**。本项目不提供任何法律意见或合规承诺；涉及合规判断请咨询专业律师。
7. **对第三方的主张由使用者承担**。因使用者的行为引发的任何第三方主张、争议、投诉或索赔，由使用者自行处理并承担全部责任，与作者及贡献者无关。
8. **权利保留**。作者保留随时修改、暂停或终止本项目的权利，且无需事先通知；本声明亦可随时更新，更新后的版本自发布之日起生效。
