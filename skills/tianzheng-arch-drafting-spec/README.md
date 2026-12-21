# tianzheng-arch-drafting-spec（可分发便携版 v1.0）

中国民用与住宅建筑施工图规范检索、制图深度核验与设计参数合规守护 Skill。纯 **Python 3.10+ 标准库零外部依赖**，解压即可在 Windows / macOS / Linux 下离线运行。

---

## 一、核心能力与目录结构

- **56 条生产规则卡（`approved`）+ 392 条边界用例**：覆盖住宅全文强条、建筑防火、无障碍通规、民建通用、施工图深度与制图统一标准；全部规则通过确定性 Python 引擎执行，杜绝大模型盲背数字幻觉。
- **54 张溯源条文卡**：全部采用跨规范唯一规范主键（`{standard_code}@{version}#{clause}`），精确锚定原 PDF 物理页码与印刷页码。
- **4 套完整结构化索引（730 条）+ 76 张零幻觉直抽表**：
  - `GB 55038-2025《住宅项目规范》`（全文强制，122 条款 + 10 表）
  - `18J811-1 / GB 50016-2014(2018)`（建筑设计防火规范图示，313 条款 + 49 表）
  - `GB 50352-2019《民用建筑设计统一标准》`（269 条款 + 7 表）
  - `09J801《民用建筑工程建筑施工图设计深度图样》`（26 深度条目 / 54 书签 + 10 表）
- **现行强制通规核销状态**：已基于官方原件核销 **`GB 55037-2022`（建筑防火通规）** 与 **`GB 55019-2021`（无障碍通规）**；**`GB 55031-2022`（民建通规）** 诚实标为 `pending_source_verification`。
- **超低 Token 紧凑输出**：单次查条文 / 查表 / 配方校验紧凑输出约 **50–660 Token**，避免长规范文档撑爆 Agent 上下文。

```text
tianzheng-arch-drafting-spec/
├── SKILL.md                  # Agent 技能触发入口、制图铁律与按需路由表
├── README.md                 # 本便携版安装与 30 秒自检说明
├── data/
│   ├── sources.json          # 21 份本地规范/图集脱敏溯源目录（含页码偏移与 SHA-256）
│   ├── rules/                # 56 条生产级结构化规则卡（JSON）
│   ├── clauses/              # 54 张精确锚定页码的溯源条文卡（JSON）
│   └── *_index.json          # 4 套完整规范/图集结构化索引
├── references/
│   ├── residential/          # GB 55038-2025 住宅强条规程 + 10 张直抽表
│   ├── fire/                 # 18J811-1 建筑防火规程 + 49 张直抽表
│   ├── civil/                # GB 50352-2019 民建通用规程 + 7 张直抽表
│   ├── drafting-depth/       # 09J801 施工图深度规程 + 10 张直抽表
│   └── tianzheng-mcp-mapping.md  # 可选：天正 MCP 映射与能力缺口清单
├── scripts/
│   ├── code_lookup.py        # 0-Token 跨规范条款/表格/规范主键 CLI 查询器
│   ├── rule_match.py         # 按项目与构件上下文自动匹配适用规则
│   ├── rule_engine.py        # 56 条确定性规则求值引擎
│   ├── recipe_guard.py       # 绘图前参数合规拦截器（BLOCKED / REVIEW / ALLOW）
│   └── drawing_audit.py      # 图纸回读审计与批量合规报告生成器
└── tests/
    ├── boundary/             # 56 组共 392 条边界测试用例
    ├── fixtures/             # 住宅配方修正前/后端到端样例
    └── test_k2_rule_engine.py # 离线全量回归与紧凑输出基准测试
```

---

## 二、开箱安装方式

适配 **Claude Code / Codex / Cursor / Antigravity / Orca** 等主流 Agent 客户端，任选其一路径解压即可（确保目标目录下直接包含 `SKILL.md`）：

| 目标工具 / 作用域 | 推荐解压路径 |
| :--- | :--- |
| **Codex / Antigravity / Orca / 通用用户级** | `~/.agents/skills/tianzheng-arch-drafting-spec/` |
| **Claude Code（全局用户级）** | `~/.claude/skills/tianzheng-arch-drafting-spec/` |
| **Claude Code / Cursor（单项目级）** | `<你的项目根目录>/.claude/skills/tianzheng-arch-drafting-spec/` |

> **环境要求**：Python `3.10+`（零第三方 pip 包依赖）。Windows 推荐使用 `python -X utf8`，macOS / Linux 可使用 `python3 -X utf8`。

---

## 三、30 秒 4 条自检命令

进入解压后的 `tianzheng-arch-drafting-spec/` 目录，依次运行以下 4 条命令（macOS/Linux 将 `python` 替换为 `python3`）：

```bash
# 1. 按跨规范唯一主键精确查条文与原 PDF 页码
python -X utf8 scripts/code_lookup.py --canonical "GB 55038-2025@2025#4.2.7(3)"

# 2. 住宅施工图参数修改前拦截（应输出 BLOCKED 及具体违规定位与修正建议）
python -X utf8 scripts/recipe_guard.py --input tests/fixtures/residential_recipe_before.json --no-fail-exit

# 3. 住宅施工图参数修改后复核（无 FAIL/ERROR，放行并提示待复核项）
python -X utf8 scripts/recipe_guard.py --input tests/fixtures/residential_recipe_after.json

# 4. 运行全量离线单元测试与 Token/延迟基准（确认全部 OK、零跳过）
python -X utf8 -m unittest discover -s tests -p "test_*.py" -v
```

---

## 四、边界与合规说明

1. **不含原版受版权保护 PDF**：本分发包仅包含结构化摘要索引、规则卡、条文锚点与参数表，不打包任何国家标准或国标图集原版 PDF；`data/sources.json` 已脱敏移除本机路径，仅保留相对文件名、页码偏移与 SHA-256 溯源信息。
2. **`GB 55031-2022` 诚实标注待核**：`GB 55037-2022`（防火通规）与 `GB 55019-2021`（无障碍通规）已完成官方原件核销；`GB 55031-2022`（民用建筑通用规范）因未随包核验原件，所有可能受其覆写的条文与规则均诚实输出 `pending_source_verification` 提示，**严禁编造条款编号或原文**，正式施工图送审前请对照官方正版规范复核。
3. **天正 MCP 映射为可选扩展**：`references/tianzheng-mcp-mapping.md` 仅用于与天正 CAD / `tianzheng-mcp` 联用时参考；**独立使用本 Skill 进行规范查询、审图与参数校验完全无需安装 AutoCAD 或天正建筑**。
