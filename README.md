# 天正建筑 MCP & 施工图规范 Skill（AutoCAD 2020 + T20 V6.0）

> 面向 **Windows + AutoCAD 2020 (`23.1s`) + 天正建筑 T20 V6.0** 的本地 **MCP 自动化制图服务** 与 **建筑施工图规范 Skill** 一体化开源仓库。

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6)](#快速上手)
[![CAD](https://img.shields.io/badge/CAD-AutoCAD%202020%20%2B%20T20%20V6.0-D9381E)](#能力矩阵118-项能力--84-项实机通过)
[![Bridge](https://img.shields.io/badge/Bridge-.NET%204.8%20In--Process%20RPC-512BD4)](#架构)
[![Capabilities](https://img.shields.io/badge/Capabilities-118%20Ops%20(84%20Live--Verified)-2EA043)](#能力矩阵118-项能力--84-项实机通过)
[![Skill](https://img.shields.io/badge/Skill-tianzheng--arch--drafting--spec-6F42C1)](#内置建筑施工图规范-skill)

---

## 核心特性

- **进程内 `.NET 4.8` 桥接（`native_bridge`）**：通过 `_NETLOAD` 加载 `TzBridgeAutoCAD2020.dll`，在 AutoCAD 2020 进程内监听 `127.0.0.1:8210`，规避老版本跨进程 COM 阻塞，直接读写天正原生实体。
- **118 项制图能力（84 项 T20 V6 实机通过）**：保留 9 个固定 MCP 顶层工具，通过 `queue_submit` 配方驱动几何、图层、块、填充、墙柱门窗板梯坡、符号标注、洁具/公卫、扶梯及隔离副本出图。
- **隔离副本 PDF/PNG 出图（`sheet.plot_pdf`）**：基于 `Database.Wblock()` 独立副本 + 毫米窗口打印 + `DWG To PDF.pc3`，配合 PyMuPDF 光栅化核验，不污染当前工作图。
- **内置施工图规范 Skill**：[skills/tianzheng-arch-drafting-spec](skills/tianzheng-arch-drafting-spec/) 内置 56 条规则卡（392 条边界用例）、4 套国标/图集索引与离线校验脚本（35/35 单测通过），支持「规范预检 → 制图 → 审图」闭环。
- **确定性队列与安全兜底**：SQLite 任务队列、独占 Worker、`$ref` 跨步引用、Watchdog 超时守护与 `acknowledge` 人工确认，避免误重放产生重复构件。

---

## 架构

```mermaid
flowchart LR
    Agent["AI Agent / MCP Client"] <--> Skill["tianzheng-arch-drafting-spec<br/>(规范查表 · 预检 · 审图)"]
    Agent <-->|stdio MCP| MCP["tianzheng-local<br/>(Python · 9 顶层工具 · SQLite 队列)"]
    MCP <-->|HTTP / JSON| RPC["TzBridgeAutoCAD2020.dll<br/>(.NET 4.8 · 127.0.0.1:8210)"]
    RPC <--> CAD["AutoCAD 2020 + 天正 T20 V6.0"]
```

> **前提**：不支持无头运行。执行制图前需打开 AutoCAD 2020 + 天正 T20 V6.0 并 `_NETLOAD` 加载桥接 DLL；涉及天正面板命令时需保持 CAD 窗口可见且未最小化。

---

## 能力矩阵（118 项能力 / 84 项实机通过）

| 能力域 | 总计 | 实机通过 | 待复验 / 联调 | 代表能力 |
|---|---:|---:|---:|---|
| **文档与实体查询** | 10 | 6 | 4 | `document.new/close/list/readback`、`entity.query/bounding_box` |
| **基础几何 / 图层 / 块 / 填充** | 30 | 30 | 0 | `line/polyline/rectangle/circle/arc/ellipse/spline`、`layer.*`、`block.*`、`entity.*`、`hatch.create/edit` |
| **原生标注 / 文字 / 标高** | 10 | 10 | 0 | `dim.aligned/linear/radial/angular/diameter`、`annotation.text/mtext`、`elevation.create` |
| **天正建筑主体构件** | 39 | 22 | 17 | `wall.*`、`opening.*`、`column.*`、`slab.*`、`stair.*`、`step.create`、`ramp.create`、`fire_zone.create` |
| **天正轴网 / 符号 / 专项标注** | 25 | 12 | 13 | `axis.from_walls`、`symbol.elevation/leader/index/arrow/section/cut/north_thumb`、`dim.t20_arc/multipoint` |
| **v1.4.0 洁具 / 扶梯 / 隔离出图** | 4 | 4 | 0 | `sanitary.fixture_create`、`sanitary.restroom_layout`（含 Ø1500 无障碍回转）、`escalator.create`、`sheet.plot_pdf` |
| **合计** | **118** | **84** | **34** | 剩余 34 项分批联调计划见 [docs/OPTIMIZATION-ROADMAP.md](docs/OPTIMIZATION-ROADMAP.md) |

> MCP 固定 9 个顶层工具：`system_diagnose`、`list_capabilities`、`queue_submit`、`queue_acknowledge`、`queue_status`、`queue_cancel`、`worker_start`、`worker_stop`、`worker_status`。实时状态以 `list_capabilities` 返回为准。

---

## 快速上手

**环境要求**：Windows 10/11（64 位）、AutoCAD 2020 + 天正 T20 V6.0、Python 3.11+（推荐 3.13；光栅出图校验需 `PyMuPDF`）。

1. **准备配置**（两份本地配置已加入 `.gitignore`）：
   ```powershell
   Copy-Item local.config.example.json local.config.json
   Copy-Item mcp-config.example.json mcp-config.json
   ```
   按本机安装路径修改 `local.config.json` 与 `mcp-config.json`。

2. **获取桥接 DLL**：
   - 直接从 [Releases](https://github.com/kakaluote1014/tianzheng-mcp-t20v6/releases) 下载归档包中的预编译 `dist/TzBridgeAutoCAD2020.dll`；
   - 或安装 .NET SDK（`net48`）后运行 `.\scripts\build_bridge.ps1` 本地编译。

3. **加载桥接并自检**：
   打开 AutoCAD 2020 + 天正 T20 V6.0，在命令行执行 `_NETLOAD` 加载 `dist\TzBridgeAutoCAD2020.dll`，然后运行：
   ```powershell
   .\launch.cmd doctor
   .\launch.cmd preview examples\wall.json
   .\launch.cmd submit examples\wall.json
   .\launch.cmd worker start
   .\launch.cmd result <job_id>
   ```

4. **接入 MCP 客户端**：将 `mcp-config.json` 合并到 Antigravity / Codex / Claude 客户端配置即可调用 `tianzheng-local`。

---

## 内置建筑施工图规范 Skill

位于 [skills/tianzheng-arch-drafting-spec](skills/tianzheng-arch-drafting-spec/)，复制到 `%USERPROFILE%\.agents\skills\tianzheng-arch-drafting-spec` 即可启用：

- 覆盖《18J811-1》《GB 50352-2019》《GB 55038-2025》《09J801》（已核销《GB 55037-2022》《GB 55019-2021》）。
- 附带 T20 V6 本地适配说明 [references/local-t20v6-notes.md](skills/tianzheng-arch-drafting-spec/references/local-t20v6-notes.md)。
- 离线自检：`python -X utf8 -m unittest discover -s skills\tianzheng-arch-drafting-spec\tests -v`

---

## 目录结构

```text
bridge/TzBridge.AutoCAD2020/           # C# .NET 4.8 进程内桥接源码
tz_mcp/                                # Python MCP 服务、调度队列与 T20 V6 能力模块
skills/tianzheng-arch-drafting-spec/   # 建筑施工图规范 Skill 与离线单测
docs/                                  # 适配文档、验收记录与优化路线图
examples/ / scripts/ / tests/ / tools/ # 示例配方、编译脚本、离线测试与探针工具
```

## 文档与致谢

- [优化清单与 34 项联调计划](docs/OPTIMIZATION-ROADMAP.md) · [AutoCAD 2020 + T20 V6 适配说明](docs/LOCAL-ADAPTATION-20261125.md) · [MCP 工具协议](docs/MCP-TOOL-SPEC.md)
- 致谢社区上游 [`aifulai348-star/tianzheng-mcp`](https://github.com/aifulai348-star/tianzheng-mcp)、`tianzheng-arch-drafting-spec` 规范 Skill 及 T30 v1.4.0 洁具/扶梯/隔离出图方案。
