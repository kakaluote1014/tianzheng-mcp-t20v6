# 天正 MCP & 天正制图 Skill 优化清单与收束路线图

> 更新日期：2026-12-21  
> 基线环境：Windows + AutoCAD 2020 (23.1s) + 天正建筑 T20 V6.0（`native_bridge` + `.NET 4.8`）  
> 当前能力规模：**118 项能力**（**84 项** `verified_live` 实机通过，**34 项**待实机联调/补验）；全局制图 Skill（`tianzheng-arch-drafting-spec`）已完成安装并通过 35/35 离线单测。

---

## 一、天正 MCP（`tianzheng-local`）优化方向

### P0｜34 项未完全实机验证命令的 T20 V6 联调收口（回来后优先执行）

当前 34 项非 `verified_live` 命令分为 3 批，建议按「先易后难」顺序逐批实机验收：

1. **第 1 批：历史基线复验（5 项）**
   - `document.save`、`document.reopen`、`entity.get`、`entity.verify`、`wall.find`
   - 现状：已有历史验证记录，当前 `native_bridge` 下只需补跑一次轻量实机冒烟并更新状态标记。

2. **第 2 批：已有定向修复、待干净环境复验（5 项）**
   - `dim.t20_radius`、`dim.t20_diameter`（已适配 `AcDbCircle`/`AcDbArc` 与 `mode_flag in (0, 2)`）
   - `axis.rect_create`、`axis.single_create`、`axis.annotate`（`panel.py` 已补 `axis_panel_totals` 容错与 `AfxFrameOrView` 回退）

3. **第 3 批：T20 V6 面板 / COM 属性差异排查（24 项）**
   - **符号与属性类型差异（3 项）**：`symbol.north_thumb_edit`（已知 `TDbSymbNorthThumb` 返回 `Incompatible property type`，需实机核对 COM 属性类型）、`symbol.index_pointer`、`symbol.leader_add_point`
   - **天正标注命令流（4 项）**：`dim.t20_three_line`（`TDim3`）、`dim.wall`（`TDimWall`）、`dim.t20_angular`、`dim.t20_merge`
   - **空间/房间命令流（3 项）**：`space.create`（`TSpArea`）、`space.edit`、`space.outline`
   - **屋顶与板对齐（5 项）**：`roof.create`（`TSlopeRoof` 边界消费未实机验证）、`roof.edit`、`roof.cusp_create`、`roof.slope_elevation_create`、`slab.align_roof`
   - **建筑细部与墙柱门窗补充（9 项）**：`apron.create`、`balcony.create`、`girder.create`、`wall.fix_corner`、`column.align_wall`、`column.poly_create`、`opening.change_label`、`opening.group_create`、`section.path_sign`

### P1｜引入 v1.4.0 高价值整图编排与拓扑保护能力

已完成 v1.4.0 中的洁具/公卫、扶梯与隔离副本 PDF/PNG 出图；后续可按需继续移植以下 6 项高频编排能力到 `native_bridge`：
- `wall.chain_create`（多段连续墙链一次性创建）
- `wall.fix_corners_batch`（批量墙角修整）
- `wall.check_connect`（整图墙体连接与闭合拓扑检查）
- `opening.batch_create`（按规则批量插入门窗）
- `elevator.create`（电梯井/轿厢生成）
- `space.search_all`（整图房间自动搜索与面积回读）

### P1｜全链路端到端实测闭环

- 选取一个标准住宅或公建平面，跑通完整工作流：
  `recipe_guard.py` 规范预检 → `tianzheng-local` 建模 → `sheet.plot_pdf` 隔离副本导出 PDF/PNG → `drawing_audit.py` 审图与视觉核验。

### P2｜工程体验与测试回归收紧

- **启动与桥接自动化**：优化 `TGStart.exe` 启动后弹窗（平台选择框 / `日积月累`）与 `_NETLOAD` 引导脚本，降低人工手动加载 DLL 的操作成本。
- **全量离线回归**：将 `tests/test_v14_sheet_sanitary.py` 与既有 465 项离线用例统一纳入一键回归脚本（避免仅跑增量测试）。
- **配置模板化**：仓库中同时维护脱敏模板 `local.config.example.json` / `mcp-config.example.json`，方便跨机器迁移或未来转为公开分享。

---

## 二、天正制图 Skill（`tianzheng-arch-drafting-spec`）优化方向

1. **规范依据补齐**：核销《GB 55031-2022 民用建筑通用规范》相关强条（当前已诚实标注待核），补齐溯源条文卡。
2. **T20 V6 能力矩阵联动**：将本地 `tianzheng-local` 的实机验证清单与参数约定同步到 `references/local-t20v6-notes.md`，让 Agent 在规划制图步骤时优先选用已实机通过的 84 项命令，自动规避未验证或易卡面板的命令。
3. **审图闭环增强**：结合 `sheet.plot_pdf` 的光栅化 PNG 输出，沉淀一套面向门宽、无障碍 Ø1500 回转空间、疏散净宽、图框比例的自动复核模板。
