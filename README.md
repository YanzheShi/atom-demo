# Atoms Demo

一句话需求 → Agent 写一个能跑的网页 → 右侧实时预览 → 接着上一版继续改。

底座是我自己的另一个项目 [`skill-engine`](https://github.com/YanzheShi/skill-engine)——
一个 skill 驱动的 agent harness（解析 skill、路由、调度工具、跑 agent loop）。
它在这里以**只读快照**的形式放在 [`vendor/`](vendor/skill-engine)，业务代码全部在 `app/` 与
`web/`，引擎代码一行没改。目标不是做一个"能生成 HTML 的对话框"，而是把 atoms.dev 那套工作台
——过程可见、版本可回、产物可托管——用一套很小的代码复现出来。

`Python 3.13` · `FastAPI` · 原生 JS 无构建 · 单机单进程

## 长什么样

| 首页 | 工作页 |
| --- | --- |
| ![首页](docs/screenshot-home.png) | ![工作页](docs/screenshot-work.png) |

生成过程按工具调用折叠成卡片，右侧预览 / 代码双 tab：

![工具卡](docs/screenshot-tool-cards.png)

发布后得到一个公开链接，并锁定当前版本：

![发布](docs/screenshot-publish.png)

## 它能做什么

- **一句话建站**：首页大输入框写需求（可拖图、可 `Ctrl+V` 粘贴截图），回车就开始，中间不用再点。
- **过程可见**：模型每次读文件、写文件、跑命令都是一张卡片，带文件名、字节数、耗时、状态；同类调用自动合并成「显示 N 个更多」。
- **两段式生成**：先便宜地出一版「需求分析 + 方案规划」，再进 agent loop 写码，避免一上来就烧 token 写错方向。
- **参考图落地**：贴设计稿时，先由一个独立的视觉调用把图读成中文描述（布局 / 配色 / 组件层级），再把这段文字塞进编码提示词，并显示在需求分析卡片里——你能看到 AI 到底读到了什么。
- **版本快照**：每轮生成落一个 `versions/v{n}/`，可切版本、看源码树、看单文件、下载 zip。
- **真·托管数据**：生成的页面里注入 `window.__ATOMS__`，可以直接 `fetch('/d/{sid}/{col}')` 读写服务端 JSON，刷新、换浏览器数据都还在。
- **发布成链接**：填个站点名就得到一个 `/s/{slug}/` 公开地址，发布时锁定版本，之后改版需要手动「更新到 vN」；支持下线与暂停。
- **生成后静态检查**：每版落盘后立刻扫一遍产物——外链资源（预览 CSP 会拦）、用了清单里的框架却没本地引入、`node --check` 语法、缺文件、只写 localStorage；命中就在预览顶部亮琥珀色条，一键把问题清单回灌给模型。

## 一次 turn 发生了什么

```
POST /api/sessions/{sid}/turns
  ├─ 预调用（max_tokens=500）→ 需求分析 + 方案规划
  ├─ ToolDispatchRunner.run() → 模型 read_file / write_file / edit_file / run_command
  │    每个工具动作经 SseHumanIO 变成一条事件 → SSE → 左栏时间线
  ├─ 工作目录整体快照到 versions/v{n}/
  └─ 右侧 iframe 加载 /p/{sid}/v{n}/ → 探针回报 ready → 记录真实渲染耗时
```

## 架构

```
浏览器 (web/, 无构建)
   │  POST /turns            SSE /stream
   ▼
FastAPI :8000 ── sessions.py ──► vendor/skill-engine（只读）
   │                  │              Registry → Router → ToolDispatchRunner
   │                  └─► store.py   data/sessions/{sid}/
   │                                   ├ turn-001.json   时间线
   │                                   ├ versions/v1..vN 产物快照
   │                                   ├ uploads/  appdata/
   │                                   └ publish.json
   └─ 单端口模式（ATOMS_SINGLE_PORT=1）：把托管路由直接挂进主应用

产物托管 :8001
   /p/{sid}/v{n}/    预览（注入探针 + __ATOMS__ 运行时）
   /s/{slug}/        发布页（live / paused 503 / unpublished 404）
   /d/{sid}/{col}    托管数据 API
   /assets/{name}    本地运行时清单（React / Vue / Alpine，产物不许引 CDN）
```

两个端口是同一个进程里的两个 uvicorn，托管端直接 import `store`，所以页面 `fetch` 走同源，
不用改 CORS、不用放宽 CSP（现有 `default-src 'self'` 就够）。部署时用单端口模式收进 80。

## 快速开始

```bash
# 1) 虚拟环境与依赖
uv venv --python 3.13 .venv
uv pip install -r requirements.txt
uv pip install -e vendor/skill-engine --no-deps     # 底座引擎以可编辑方式挂进来

# 2) 模型配置（缺 config.yml 会启动失败）
cp config.example.yml config.yml                    # 然后把 ${ATOMS_API_KEY} 换成你自己的 key

# 3) 启动
.venv\Scripts\python.exe run.py                     # Windows
# .venv/bin/python run.py                           # macOS / Linux
```

打开 <http://127.0.0.1:8000>，产物托管在 <http://127.0.0.1:8001>。

`config.example.yml` 只有一份 `secondary` profile，任何 OpenAI 兼容接口都能填：

```yaml
profiles:
  secondary:
    base_url: https://api.agnes-ai.cn/v1
    api_key: ${ATOMS_API_KEY}
    model: agnes-3.0-flash
    vision: true      # 贴参考图时需要
```

`config.yml`、`data/`、`logs/` 都在 `.gitignore` 里，不会入库。

> `vendor/skill-engine` 是底座的**源码子集**（`src/` + 打包信息）。原仓库里的 `config.yml`、
> `demo/`、`skills/` 等个人内容不入库，`skills/` 只留了一个 `.gitkeep` 占位，保证打包配置不报错。
> 本项目只用到自己的 `skills/webgen`。

## 目录结构

```
app/
  config.py          全局设置（把 SKILL_ENGINE_CONFIG_YAML 指向本项目）
  sse_human_io.py    ★ 核心接缝：引擎的 emit_* → 结构化事件
  sessions.py        一次 turn：预分析 → agent loop → 版本落盘 → 等浏览器回报
  engine.py          ★ 与底座的唯一接缝（换 harness 只改这里）
  lint.py            生成后静态检查：外链 / 框架未引入 / 语法 / 缺文件 / 存储
  runtime.py         读 web/vendor/manifest.json：路由白名单 / 生成提示 / 静态检查共用一个清单
  main.py            主应用 :8000（API + SSE + 静态资源）
  preview_server.py  产物托管 :8001（探针注入 + CSP + 托管数据 API + /assets）
  store.py           会话 / 轮次 / 版本 / 发布状态的磁盘存储
skills/webgen/       ★ 生成契约（唯一调质量的地方，改 .md 不动代码）
web/                 两页 UI，原生 JS，无构建
web/vendor/          react / vue / alpine 的 UMD（给产物用的本地运行时，不走 CDN）+ manifest.json
vendor/skill-engine/ 底座，只读
docs/                评审说明 / 部署 / 实现方案 / 截图
deploy/install.sh    systemd + nginx + iptables 一键装
```

## 几个关键取舍

- **不接管引擎，只做两层接缝。** 一层是 `SseHumanIO(HumanIO)`：把引擎的 `emit_tool / emit_result / emit_thinking / emit_command` 转成带 `ts` 和 `elapsed_ms` 的 JSON，再用 `loop.call_soon_threadsafe` 从 worker 线程推回 asyncio 队列。另一层是 `app/engine.py`：业务层只认 `chat / chat_vision / run_skill` 四个入口，不认识 `MatchResult`、`$ARGUMENTS`、`ToolDispatchRunner` 这些底座词汇。引擎代码一行没改，换 harness 时也只需要重写这一个文件。
- **不靠模型自觉。** 参考图不让模型"自己决定去看"，而是确定性地单开一次视觉调用，结果拼进提示词。同理，生成质量靠 `skills/webgen/SKILL.md` 里的硬约束（三文件、零依赖、行数上限、自检清单）来保证，而不是靠提示词求它。
- **状态在磁盘，不在对话里。** 每轮以工作目录的现状为准，模型靠 `read_file` 看当前代码，而不是把整页代码塞进上下文。这样改第三版时上下文不会爆。
- **托管数据而不是 `localStorage`。** 生成物如果只写 `localStorage`，换个浏览器就没了，算不上"应用"。所以给了 `/d/{sid}/{col}` 一套最小 CRUD，并在生成契约里明确写"只写 localStorage 视为不合格"。
- **两个端口而不是一个。** 开发态把生成物放在 8001，模拟真实部署的跨源边界，也避免生成物的 `localStorage` 与主应用同源污染；部署时再合到单端口。

换一个底座的代价，就是重写 `app/engine.py` 里的四个方法（`chat` / `chat_vision` / `run_skill` / `describe`，约 80 行），然后删掉 `vendor/`。
`sessions.py`、`main.py`、`web/` 一行都不用动——`tests/test_engine_adapter.py` 会用 AST 拦住任何"临时 import 一下底座"的捷径。

更多背景与优先级判断见 [`docs/评审说明.md`](docs/评审说明.md)。

## 部署

nginx 80 → 应用 8000，systemd 常驻，`ATOMS_SINGLE_PORT=1` 把托管路由合进主应用。
完整步骤（含 iptables、日志、更新代码、加回访问口令）见 [`docs/部署.md`](docs/部署.md)。

```bash
sudo bash deploy/install.sh          # 在服务器上，仓库根目录执行
```

## 已知限制

- 编码主模型是 `agnes-3.0-flash`；同账号下 `deepseek-v4-flash`、`glm-5.2` 返回 400 `no available model instance`，不可用。
- 没有 token 级流式（引擎本身不支持），进度按「阶段 + 工具」粒度呈现。
- 生成后只做**确定性静态检查**（外链资源、框架未引入、`node --check`、缺文件、只写 localStorage），不做完整安全扫描：没有密钥正则、没有 HTML 闭合校验、没有外链图片策略。
- 版本只能切换查看，还不能「Restore this version」。
- 单机单用户，没有账号体系；产物 CSP 禁外网，保证断网也能演示。
- **内置的前端运行时只有 React 18 / Vue 3 / Alpine.js 3 三个**（`web/vendor/manifest.json`）。清单外的框架不引外链（会被 CSP 拦成白屏），会用原生 JS 或最接近的方案实现，并在收尾说明里注明「当前环境未内置 X」。要加新库，往 `web/vendor/` 放文件、在 manifest 里加一条即可，路由、提示词、静态检查三处自动生效。
- 预览 iframe 带 `sandbox="allow-scripts allow-same-origin"`：产物要读写同源托管存储，就必须给 same-origin，浏览器因此会提示「可逃逸沙箱」。demo 里可接受（产物是自己生成的）；要收紧就得给产物独立域名并去掉 same-origin，那样 localStorage 也用不了了。

## 安全边界（重要）

这是一个**本地开发用的 demo**，不是能直接挂公网的产品：

- 没有鉴权，任何人打开页面都能建会话；
- Agent 带着终端工具（`security_mode: permissive`，`sandbox.enabled: false`），拿到地址的人可以让它在你的机器上跑命令，并消耗你的模型额度；
- 默认走 HTTP 明文。

要放到公网上，至少做三件事：加回 nginx Basic Auth、上 HTTPS、把 `config.yml` 里的 key 换成有额度上限的独立 key。
`docs/部署.md` 里有一键加回口令的命令。

## 测试

```bash
.venv\Scripts\python.exe -m pytest        # 106 个用例，约 4 秒
```

覆盖的是**不需要模型**的那部分——生成的确定性在生成契约里，代码的确定性在这里：

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_store.py` | 会话 / 轮次 / 版本快照（跳过运行时垃圾）/ 托管数据 CRUD / 100 线程并发写 / slug 查询 |
| `tests/test_api_main.py` | 会话接口、附件类型与 5MB 限制、版本文件与源码、发布流程与 slug 冲突、zip 下载 |
| `tests/test_preview.py` | 预览注入（探针 + `__ATOMS__` + CSP）、路径穿越、发布三态（live / paused / unpublished）、托管数据 API 参数校验 |
| `tests/test_timeline.py` | 工具调用 FIFO 配对、失败判定、叙述合并、真实事件流回放 |
| `tests/test_lint.py` | 外链脚本/样式/图片、框架未引入（React/Vue/Alpine）、缺文件、localStorage 警告、`/assets` 白名单与 404 |
| `tests/test_engine_adapter.py` | 用 AST 盯着接缝：除 `engine.py` 与 `sse_human_io.py` 外，任何模块 import `skill_engine` 都会失败 |

`tests/fixtures/todo.events.jsonl` 是一次真实生成的事件流快照（27 条），用来回归「事件 → 时间线」的归约逻辑——不起服务、不调模型，毫秒级跑完。

**故意没覆盖的**：`run_turn` 的完整链路。它要调 LLM，一次 40–70 秒且输出不确定，写进单测等于在测模型而不是测代码。这部分靠人工验收加 `tools/e2e_upload.py`（手工跑的端到端检查，会真花钱）。

`pytest.ini` 用 `testpaths = tests` 把范围锁死：`vendor/skill-engine` 带着上游自己的测试，`tools/` 下有会真调模型的脚本，都不能被顺手抓进来。

## 调试

```bash
.venv\Scripts\python.exe tools\probe_run.py     # 不经 Web，直接跑一次 agent loop
.venv\Scripts\python.exe tools\e2e_upload.py    # 端到端验附件链路（真调模型，约 30s）
```

前端 URL 开关：

| 参数 | 作用 |
| --- | --- |
| `?no_sse=1` | 断开 SSE，只渲染落盘的时间线（截图用） |
| `?open=1` | 展开所有工具卡 |
| `?tab=source` | 直接进代码面板 |
| `?pub=1` | 打开发布面板 |
| `?auto=<需求文本>` | 自动走一遍「首页 → 工作页」 |

## License

[MIT](LICENSE)

底座 [`skill-engine`](https://github.com/YanzheShi/skill-engine) 是本仓库作者的另一个 MIT 项目，
其许可证原文见 [`vendor/skill-engine/LICENSE`](vendor/skill-engine/LICENSE)。
`vendor/` 里的是上游代码的快照（只保留 `src/` 与打包信息），上游更新后重新同步即可。
