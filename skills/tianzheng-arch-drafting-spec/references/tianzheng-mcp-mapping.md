# 天正 MCP（tianzheng-mcp）统一建筑规范制图映射与能力缺口清单

> **基线来源**：严格对照只读 `<tianzheng-mcp>/docs/MCP-TOOL-SPEC.md`（v1.1 候选，112 条 capability，AutoCAD 2024 + T20 V9 真机 `verified_live` 记录；本文件为天正 MCP 联用可选扩展），覆盖 **`18J811-1`（防火）+ `GB 50352-2019`（民建通用）+ `GB 55038-2025`（住宅全文强制）+ `09J801`（施工图深度）**，**绝不虚构不存在的工具**。

---

## 一、建筑规范制图需求 ↔ 天正 MCP 现有工具统一映射表

### A. 建筑防火制图映射（18J811-1 / GB 50016）

| 制图任务 | 规范依据 | 绑定状态 | 可用 `tianzheng-mcp` 工具（均为 `verified_live` 除非另注） | 工程实施配方与注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **F1. 防火分区界线与面积标注** | `18J811-1` §5.3.1–5.3.5 (p.81–88) | `supported` | `fire_zone.create`（`FIRE` 层 `TDbFireZone`）；`space.create`/`space.outline`；`annotation.mtext` | 用 `fire_zone.create` 绘闭合防火分区；`space.create` 核单间净面积；以 `annotation.mtext` 标明分区编号、面积及自喷增倍状态。 |
| **F2. 防火墙 / 防火隔墙绘制与改厚** | `18J811-1` §6.1.1 / §6.2.2–6.2.4 (p.162–167) | `partial` | `wall.create`/`split`/`edit`/`set_thickness`/`set_height`、`hatch.create`、`layer.create`、`entity.set_layer` | 可建墙改厚（≥200/240mm）并调高至板底；无原生防火墙耐火等级属性，须自建 `FIRE_WALL` 层配 `hatch.create` + `3.00h 防火墙` 引出标注。 |
| **F3. 防火门 / 疏散门布置、改宽、改向与编号** | `18J811-1` §5.5.18 / §6.4.11 / §6.5.1 (p.135, 184–188) | `partial` | `opening.create`（仅 `普通门`/`普通窗`）、`opening.edit`、`opening.mirror`（`TMirWinLR`/`TMirWinIO`）、`opening.relabel`/`change_label` | **限制（SPEC §7.1）**：无原生防火门/防火窗/卷帘类型；过渡方案：建普通门 → `opening.edit` 改洞口宽（反算门框扣减保净宽）→ `opening.mirror` 翻向疏散方向 → `opening.relabel` 写 `FM甲/乙/丙` 编号。 |
| **F4. 防火卷帘 / 挡烟垂壁 / 管井封堵表达** | `18J811-1` §6.5.3 / §6.2.9 (p.172, 189) | `gap` | 退化用 `polyline.create`、`line.create`、`block.define`/`insert`、`symbol.leader` | 无原生防火卷帘、挡烟垂壁、防火阀、管井防火封堵构件及卷帘宽 `≤10m` / `≤1/3 且 ≤20m` 校核 op。 |
| **F5. 疏散楼梯间与防烟前室建模** | `18J811-1` §5.5.10–5.5.12 / §6.4.1–6.4.3 (p.121–125, 176–182) | `partial` | `stair.rect_create`（**单跑宽硬限 ≤1230 mm**）；`wall.create` + `space.create`（核前室 ≥6/10/4.5 m²）；`dim.linear`（核短边 ≥2.4m） | **限制（SPEC §4.1 & §7.2）**：`stair.rect_create` `width > 1230 mm` 落回 1230 并报 `unknown_outcome`，无法满足高层医疗 `1.30m` 梯段；`stair.create` 未真机验证；无剪刀梯原生工具。 |
| **F6. 安全出口间距 / 防火墙转角 / 疏散距离核验** | `18J811-1` §5.5.2 (≥5m) / §5.5.17 / §6.1.4 (≥4m) (p.115, 130, 163) | `partial` | `dim.linear`/`aligned`/`t20_multipoint`/`wall`、`polyline.create`、`symbol.arrow`、`entity.query`/`bounding_box` | 可精准标注净距与折线路径；缺少自动求门洞最近边缘净距与避墙最短疏散路径的审计 op。 |
| **F7. 总图防火间距 / 消防车道 / 回车场 / 登高场地** | `18J811-1` §5.2.2 / §7.1–7.2 (p.75, 198–208) | `partial` | `polyline.create`、`rectangle.create`、`arc.create`、`dim.linear`/`radial`/`t20_radius`、`hatch.create`、`symbol.north_thumb`/`leader` | 缺少图层线型（`DASHED`/`CENTER`）与线宽控制（`layer.create` 仅支持 `name`/`color`）。 |
| **F8. 消防电梯前室 / 救援窗 / 避难层标注** | `18J811-1` §5.5.23 / §7.2.4 / §7.3 (p.144, 209–215) | `partial` | `symbol.leader`/`index`/`elevation`、`annotation.mtext`、`block.define`/`insert` | 救援口标志、避难区净面积标注均需自定义块 + 引出标注拼装。 |
| **F9. 图纸只读巡检与合规回读** | 全书强条回读 | `partial` | `document.list`、`document.readback`、`entity.query`、`entity.get`、`entity.bounding_box` | `document.list` 不推断门窗宿主墙，`entity.get` 不返回门开启方向 DXF `70` 语义与防火等级。 |

### B. 民建通用设计制图映射（GB 50352-2019）

| 制图任务 | 规范依据 | 绑定状态 | 可用 `tianzheng-mcp` 工具（均为 `verified_live` 除非另注） | 工程实施配方与注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **C1. 常规门窗定位、开启调整、窗台高与组合门窗** | `GB 50352` §3.5.2 / §6.11.6–6.11.9 (p.16, 42–43) | `partial` | `opening.create`（普通门/普通窗）、`opening.edit`（改 `width`/`height`/`sill`/`text_height`）、`opening.move`、`opening.mirror`、`opening.group_create`、`opening.relabel` | 可写 `sill`（如 `800`/`900 mm`）并翻转门开启方向、合并同墙组合门窗；**但无窗开启方式（内开/外开/悬窗）属性、无低窗台自动加护栏、无门扇开足防碰撞与不跨变形缝自动检查**。 |
| **C2. 常规楼梯踏步高宽、梯段宽与净高标注** | `GB 50352` §6.8.2–6.8.10 (p.36–38) | `partial` | `stair.rect_create`（`height`/`steps`/`step_width`/`width≤1230`）、`dim.linear`、`symbol.elevation`、`symbol.leader` | 可精确设 `steps`（3~18级/跑）与 `step_width`（如 `260/280/300 mm`）；**受单跑宽 `≤1230 mm` 限制**，人员密集/大中学双股上限或三股人流梯段（`≥1300~1800 mm`）无法直接生成；缺梯段净高 `2.2m` / 平台过道 `2.0m` 空间校验。 |
| **C3. 台阶、散水、阳台与室外坡道/临空栏杆** | `GB 50352` §6.7.1–6.7.4 (p.35–36) | `partial` | `step.create`（`TStep` 台阶）、`balcony.create`（`TBalcony` 阳台）、`apron.create`（`TOutlna` 散水）；坡道与栏杆仅能用 `polyline`/`line`/`hatch`/`symbol.arrow` 示意 | 已有原生台阶/阳台/散水工具；**缺少原生坡道（`TRamp`）及防护栏杆（1.05/1.10/1.20 m + 竖杆 ≤0.11 m）建模与属性检查工具**。 |
| **C4. 房间面积/命名、卫生间隔间与母婴室布置** | `GB 50352` §6.6.4–6.6.6 (p.33–35) | `partial` | `wall.create`、`space.create`/`space.edit`/`space.outline`、`dim.wall`、`dim.t20_three_line`、`block.define`/`insert` | 可用 `space.create` 校母婴室 `≥10m²` 及房间净面积；厕浴隔间尺寸（`表 6.6.4`）与洁具净距（§6.6.5）需自定义块 + 手工标注复核。 |
| **C5. 电梯井道、候梯厅深度与自动扶梯** | `GB 50352` §6.9.1–6.9.2 (p.38–40) | `gap` | 仅能退化用 `wall.create` + `rectangle.create` + `line.create`（井道叉线）+ `dim.linear` 校核候梯厅深度与扶梯畅通区（`≥2.5/3.5m`） | 无原生电梯、扶梯、人行道图元工具，也无按轿厢深度 `B` 自动校核 `表 6.9.1` 候梯厅深度能力。 |
| **C6. 坡屋面排水、外墙保温与结构构件配合** | `GB 50352` §6.10.2 / §6.14.2 / §7.3 (p.41, 44–45, 51) | `supported` | `roof.create`、`roof.slope_elevation_create`、`roof.edit`、`roof.cusp_create`、`slab.create`/`edit`/`align_roof`、`wall.add_insulation`、`girder.create` | 天正原生坡屋顶、屋面坡角/标高、楼板齐屋顶、外墙保温层及梁生成均已 `verified_live`；平屋面 `2%/3%` 找坡排水箭线与天沟仍需 `symbol.arrow`/`polyline` 辅绘。 |
| **C7. 总图退线、基地道路、缓冲段与建筑高度控制** | `GB 50352` §4.2–4.5 / §5.2–5.3 (p.17–27) | `partial` | `axis.rect_create`/`single_create`/`annotate`、`polyline.create`、`arc.create`、`dim.linear`/`t20_multipoint`、`symbol.elevation`/`section` | 可绘道路红线/建筑控制线/缓冲段（5.5/7.5m）与标高；缺线型控制（见 `GAP-FIRE-03`）及立面/剖面高度自动算式校验。 |

### C. 住宅全文强制新规映射（GB 55038-2025）

| 制图任务 | 规范依据 | 绑定状态 | 可用 `tianzheng-mcp` 工具 | 工程实施配方与注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **R1. 住宅层高 `≥3.00m`、实心板厚 `≥100mm` 与室内净高** | `GB 55038` §4.1.2 / §5.0.4 (p.12, 18) | `partial` | `wall.set_height`（置 `3000 mm`）、`slab.create`/`slab.edit`（`thickness ≥ 100 mm`）、`girder.create`、`space.create` | 可设墙高与板厚，但无自动按“层高-板厚/梁高-面层”核验卧室/起居室 `≥2.60m` 与厨卫 `≥2.20m` 净高的审计 op（见 `GAP-CIVIL-06`/`GAP-DEPTH-06`）。 |
| **R2. 套内使用面积与过道/户门净宽校验** | `GB 55038` §4.1.1 / §4.1.4 / §4.1.6 / §4.1.13–4.1.14 (p.12–13) | `partial` | `space.create`/`space.edit`（核卧 `≥5/9m²`、厨 `≥3.5m²`、卫 `≥2.5m²`）、`dim.linear`、`opening.edit` | `space.create` 读回精确净面积；门洞宽需人工反算扣框（户门净宽 `≥0.90m`、卧 `≥0.80m`、厨卫 `≥0.70m`），缺自动门宽与过道净宽体检。 |
| **R3. 住宅 4 层/9m 电梯井与担架轿厢布置** | `GB 55038` §4.2.3–4.2.4 (p.15) | `gap` | 仅可退化用 `wall.create` + `rectangle.create` + `dim.linear` 校验井道不贴卧室及宽 `1.60×1.50`/深 `1.10×2.10m` 轿厢 | 无原生住宅电梯井与担架轿厢校核图元（见 `GAP-CIVIL-04`/`GAP-DEPTH-06`）。 |
| **R4. 住宅阳台与公共临空 `≥1.20m` 栏杆、楼梯井 `≤0.11m`** | `GB 55038` §4.1.15 / §4.2.2 / §4.2.8 (p.14–16) | `partial` | `balcony.create`、`stair.rect_create`（`width 1000~1100 mm` 处于 `≤1230` 可用区间！）、`symbol.leader` | 住宅单跑梯宽 `1000/1100mm` 可由 `stair.rect_create` 正常生成；但楼梯井净宽默认 `100~160mm` 无法显式校验 `>0.11m` 防坠措施，阳台无 `1.20m` 栏杆高度属性。 |
| **R5. 住宅隔声/防水/空调板与机电提资标注** | `GB 55038` §4.1.9 / §4.2.12 / §6.1.2–6.1.4 (p.13, 16–20) | `partial` | `wall.add_insulation`、`slab.create`（空调板）、`symbol.leader`、`annotation.mtext` | 分户墙/楼板隔声等级（`≥50/48dB`, `≤65dB`）、厨卫防水翻起高度（`2.0/1.2/0.25m`）及排水管禁贴卧室共墙均须借文字/引出标注人工表达。 |

### D. 施工图设计深度表达映射（09J801）

| 制图任务 | 规范依据 | 绑定状态 | 可用 `tianzheng-mcp` 工具 | 工程实施配方与注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **D1. 平面图轴网、轴号与外墙三道尺寸** | `09J801` §4.3.4-1/2 / §4.1.1-4 (p.15–16, 23, 25) | `supported` | `axis.rect_create`/`single_create`/`from_walls`/`annotate`、`dim.t20_three_line`、`dim.wall`、`dim.t20_multipoint`、`dim.t20_merge`、`dim.linear`/`aligned` | `axis.annotate` 生成 `AXIS` 层轴号与轴间尺寸，`dim.t20_three_line`（`TDim3`）直接生成门窗洞口与轴线标注；须人工按 1:100 比例核对三道尺寸间距与字高。 |
| **D2. 平面图标高、剖切符号、指北针、详图索引与房间标注** | `09J801` §4.3.4-1/11/12/13/15 (p.15–18, 23, 25) | `supported` | `symbol.elevation`、`symbol.section`、`section.path_sign`、`symbol.north_thumb`/`north_thumb_edit`、`symbol.index`/`index_pointer`/`section_index`/`point_index`、`symbol.cut`/`arrow`/`leader`/`leader_add_point`、`space.create`/`edit` | 底层平面所需标高、剖切符、指北针（1:100 直径 `2400mm`）、节点/剖切索引与房间名/面积均已有 `verified_live` 原生天正符号工具；但多楼层标准层纵向堆叠标高仍需多次调用 `symbol.elevation` 排列。 |
| **D3. 门窗编号与标准门窗表 / 装修做法表 / 电梯选型表** | `09J801` §4.3.3 / §4.4.7 (p.6, 10, 14, 45–46) | `gap` | 仅 `opening.relabel`/`change_label` 可写单樘编号；表格仅能退化用 `line.create` + `annotation.text` 硬拼 | **无原生 CAD 表格（`AcDbTable`）或天正门窗表（`TWinTable`）/工程做法表自动统计生成工具**（见 `GAP-DEPTH-02`）。 |
| **D4. 施工图封面、图框标题栏、会签栏、图纸目录与图名比例** | `09J801` §4.1.2 / §4.3.2 / §4.3.4-19 (p.3–5, 15) | `gap` | 仅能退化用 `rectangle.create` + `line.create` + `annotation.text`/`mtext` 手工绘制 | 无原生图框插入（`TTk`/`TitleBlock`）、布局视口/打印比例设置、图纸目录自动汇总与标准双线图名比例符号 op（见 `GAP-DEPTH-01`、`GAP-DEPTH-03`）。 |
| **D5. 立面图、剖面图与墙身/楼梯/机房放大详图绘制** | `09J801` §4.3.5–4.3.7 (p.28–44) | `gap` | 仅能用二维基础图元（`line`/`polyline`/`hatch`/`dim.linear`/`symbol.elevation`）手工绘制 | 无天正建筑三维楼层拼装与立面/剖面自动投影生成 op（`TElevation`/`TSection`），也无立面线型层次与剖面竖向三道尺寸模板（见 `GAP-DEPTH-04`）。 |
| **D6. 单图平面深度必画必标完整度自动核验** | `09J801` §4.3.4 全 20 条 (p.15–19) | `partial` | 可用 `document.list` + `entity.query` 统计是否存在 `AXIS`/`PUB_DIM`/`DIM_ELEV`/`DIM_SYMB`/`DIM_IDEN`/`SPACE`/`FIRE` 层实体 | 只能做粗粒度图层实体存在性盘点，缺少一键判别底层/标准层/屋面层各自必标要素是否缺失的专用只读体检 op（见 `GAP-DEPTH-05`）。 |

---

## 二、《天正 MCP 统一建筑制图能力缺口清单》（反哺后续 Wave 开发）

### A. 防火制图缺口（沿用既有编号 `GAP-FIRE-01..08`）

| 缺口编号 | 优先级 | 缺口能力名称 | 对应规范依据（18J811-1） | 现状瓶颈（MCP-TOOL-SPEC.md） | 建议新增/扩展 MCP Op 方向 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **GAP-FIRE-01** | **P0** | **原生防火门/防火窗/防火卷帘及等级属性** | §6.1.5 / §6.5.1–6.5.3 / §5.5.27 (p.154, 164, 188–189) | `opening.create` 仅支持 `普通门`/`普通窗`（SPEC §7.1），无甲/乙/丙级、常开/常闭、外开一键设置 | 扩展 `opening.create` 或新增 `opening.fire_door_create` / `opening.fire_shutter_create` |
| **GAP-FIRE-02** | **P0** | **突破 1230 mm 上限的疏散楼梯 & 剪刀楼梯间** | §5.5.10 / §5.5.18 / §6.4.2–6.4.3 (p.121, 135, 178–179) | `stair.rect_create` 单跑宽硬限 `≤1230 mm`（SPEC §4.1）；无剪刀梯工具 | 扩展 `stair.rect_create` 暴露 `stairwell_width` 突破 1230 mm；新增 `stair.scissor_create` |
| **GAP-FIRE-03** | **P0** | **图层线型与线宽控制（`linetype` / `lineweight`）** | 18J811-1 §7.1–7.2 & 09J801 防火分区粗点划线 | `layer.create`/`edit` 仅支持颜色/开关/冻结/锁定，不支持 `DASHED`/`CENTER`/`DASHDOT`/线宽 | 扩展 `layer.create`/`layer.edit` 增加 `linetype`、`lineweight` 参数 |
| **GAP-FIRE-04** | **P1** | **防火分区属性与自动面积合规校核** | §5.3.1 / §5.3.4–5.3.5 (p.81, 87–88) | `fire_zone.create` 仅建边界，无法读回/校验分区面积与自喷上限 | 新增 `fire_zone.inspect` / `fire_zone.edit` |
| **GAP-FIRE-05** | **P1** | **门洞净距与疏散路径几何体检工具** | §5.5.2 (≥5m) / §5.5.17 / §6.1.4 (≥4m) / §6.4.1 (≥1m) | 无自动计算门窗最近边缘净距与沿走道最短疏散路径的只读审计 op | 新增 `audit.opening_clearance` 与 `audit.evac_path_length` |
| **GAP-FIRE-06** | **P1** | **防火墙 / 防火隔墙耐火等级语义标记** | §6.1.1 / §6.2.1–6.2.4 / §5.4.10–5.4.13 (p.104–110, 162–167) | `TDbWall` 无 `3.00h/2.00h` 耐火等级语义及自动防火填充 | 新增 `wall.set_fire_rating`（或标准化图层 + XDATA 配方） |
| **GAP-FIRE-07** | **P2** | **总图消防车道 & 登高操作场地参数化图元** | §7.1.8–7.1.9 / §7.2.1–7.2.2 (p.203–208) | 手工拼 `polyline`/`arc`/`rectangle`/`hatch`，易漏标净宽与转弯半径 | 新增 `site.fire_lane_create` / `site.rescue_pad_create` |
| **GAP-FIRE-08** | **P2** | **外墙消防救援口与国标防火图例标准块库** | §7.2.4–7.2.5 / §6.2.9 / §6.5.1 (p.172, 188, 209–210) | 需重复 `block.define` 绘制救援口、防火阀、疏散指示等图例 | 预置国标防火图例块库或新增 `symbol.fire_rescue_window` |

### B. 民建通用制图缺口（沿用既有编号 `GAP-CIVIL-01..06`）

| 缺口编号 | 优先级 | 缺口能力名称 | 对应规范依据（GB 50352-2019） | 现状瓶颈（MCP-TOOL-SPEC.md） | 建议新增/扩展 MCP Op 方向 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **GAP-CIVIL-01** | **P0** | **门开启方向 DXF `70` 语义读回与开足防干涉审计** | §6.11.9-5/7/8 (p.43) & 18J811-1 §6.4.11 (p.185) | `entity.get`/`document.list` 不返回门开启朝向与扫掠包络，无法判别门扇是否挡道、门斗 `<0.8m` 或跨变形缝 | 扩展 `entity.get` 返回 `swing_flags`/`swing_arc_bbox`，新增只读 `audit.door_swing_clearance` |
| **GAP-CIVIL-02** | **P0** | **窗开启形式属性与低窗台/凸窗防护自动校验** | §6.11.6-2/3/4 / §6.11.7 / §6.12.4 (p.42–43) & `GB 55038` §4.1.16 | `opening.create`/`edit` 仅有 `sill` 数值，无内开/外开/悬窗/推拉属性，无法校验低窗台与凸窗防护 | 扩展 `opening.edit` 支持 `open_style`/`safety_glass`/`guardrail_height` 或新增 `audit.window_sill_safety` |
| **GAP-CIVIL-03** | **P1** | **原生坡道（`TRamp`）与临空防护栏杆图元** | §6.7.2–6.7.4 (p.35–36) & `GB 55038` §4.1.15/4.2.8 | 有 `step.create`/`balcony.create`/`apron.create`，缺原生坡道与 `1.20m` 防护栏杆建模 op | 新增 `ramp.create`（封装天正 `TRamp`）与 `railing.create`（记录高度与竖杆净距） |
| **GAP-CIVIL-04** | **P1** | **电梯井道 / 候梯厅与自动扶梯原生图元及净空校验** | §6.9.1–6.9.2 / 表 6.9.1 (p.38–40) & `GB 55038` §4.2.4 | 无原生电梯、扶梯图元，无法按 `B` 校候梯厅深度与住宅担架轿厢尺寸（`1.60×1.50` / `1.10×2.10m`） | 新增 `elevator.create` / `escalator.create` 及井道/候梯厅/担架轿厢只读校验 |
| **GAP-CIVIL-05** | **P1** | **标准门窗表一键生成与“洞口宽→净宽”批量核验** | §3.5.2 / §6.11.2 (p.16, 42) & `GB 55038` §4.1.14 & `09J801` §4.4.7 | `opening.relabel` 仅逐个改号，无全图门窗统计汇总表（`TWinTable`）及扣门框净宽自动化校验 | 新增 `schedule.opening_table`（只读统计导出 JSON/表格）并附门框扣减净宽核验 |
| **GAP-CIVIL-06** | **P2** | **变形缝图元、卫浴标准块库与净高（梁底/吊顶）碰撞检查** | §6.3.2–6.3.3 / §6.6.4–6.6.5 / §6.10.5 & `GB 55038` §4.1.2 | 无原生变形缝构件、缺洁具标准块库及基于板底/梁底标高的 `2.60/2.20/2.0m` 净高核验 | 新增 `joint.create`（变形缝）与 `audit.clear_height`（按层高与梁高/板厚计算净高） |

### C. 施工图深度与住宅新规专属缺口（新增 `GAP-DEPTH-01..06`）

| 缺口编号 | 优先级 | 缺口能力名称 | 对应规范依据（09J801 / GB 55038） | 现状瓶颈（MCP-TOOL-SPEC.md） | 建议新增/扩展 MCP Op 方向 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **GAP-DEPTH-01** | **P0** | **国标图框、标题栏、会签栏与图纸目录生成** | `09J801` §4.1.2 / §4.3.2 (p.3–5, `table_01..03`) | 无图框（A0–A4）、标题栏、图纸集/布局视口与打印比例（`1:50/1:100/1:200`）管理 op，无法直接输出成套施工图卷册 | 新增 `sheet.titleblock_insert`（封装天正 `TTk`）、`layout.viewport_create` 与 `schedule.sheet_list` |
| **GAP-DEPTH-02** | **P0** | **原生表格图元与门窗表/室内装修做法表/面积汇总表** | `09J801` §4.3.3 / §4.4.7 (p.6, 10, 14, 45–46, `table_04/05/08/09`) | 112 条 capability 中无 `AcDbTable` / 天正表格（`TTable` / `TWinTable`）创建与编辑工具，所有规范统计表只能退化用散线+单行文字硬拼 | 新增 `table.create`（纯 COM `AddTable`）及 `schedule.opening_table` / `schedule.finish_table` |
| **GAP-DEPTH-03** | **P1** | **标准双线图名比例符号与多楼层堆叠标高** | `09J801` §4.3.4-19 / §4.1.4-2 (p.15, 18, 23, 25) | 无原生图名标尺（双横线图名+比例+本层建筑面积）符号；`symbol.elevation` 每次仅标单值，标准层多楼层堆叠标高需手工排布 | 新增 `symbol.drawing_title` 与 `symbol.elevation_stack`（支持多楼层列表 `3F..8F` 自动对齐排布） |
| **GAP-DEPTH-04** | **P1** | **建筑立面图 / 剖面图自动投影与竖向三道尺寸** | `09J801` §4.3.5–4.3.6 (p.28–32) | 仅有平面构件与剖切符号（`symbol.section`/`section.path_sign`），无天正楼层表拼装、自动生成立面/剖面图及外部竖向三道尺寸能力 | 规划 Phase-2 楼层表管理（`project.floor_table`）与 `view.elevation_generate` / `view.section_generate` |
| **GAP-DEPTH-05** | **P1** | **平面图深度必画必标完整度只读体检器** | `09J801` §4.3.4 全 20 条 (p.15–19) | 仅能逐类调用 `entity.query`，无按图种（底层/标准层/地下室/屋面）一键核查轴号、三道尺寸、门窗号、标高、房间名面积、指北针、剖切符、图名比例是否齐全的能力 | 新增只读 `audit.plan_depth_completeness(sheet_type="ground"|"typical"|"roof"|"basement")` |
| **GAP-DEPTH-06** | **P1** | **GB 55038-2025 住宅新规强条一键体检器** | `GB 55038` §4.1.1–4.1.17 / §4.2.1–4.2.8 / §5.0.4 / §6.1.2 (p.12–19) | 无法自动联动核验住宅层高 `≥3.00m`、板厚 `≥100mm`、套内最小面积（卧 `5/9`/厨 `3.5`/卫 `2.5m²`）、4 层电梯及担架轿厢、梯井 `≤0.11m`、阳台/公共栏杆 `≥1.20m` 及外窗/阳台通风比 `5%/10%` | 新增只读 `audit.residential_gb55038`（组合 `wall`/`slab`/`space`/`opening`/`stair` 属性批量出合规报告） |

---

## 三、真机实测已验证实战配方与避坑规则（2026-12-09 轨迹蒸馏）

> 以下真机实战规则全部来自 AutoCAD 2024 + T20 V9 真机实战绘制、跨任务只读回读与建筑师级视觉审图蒸馏，调用 `tianzheng-mcp` 绘制施工图平面时必须遵守：

1. **共线同厚外墙自动合并与动态宿主寻址配方**：
   - **实测现象**：连续绘制多段共线同厚外墙（如南外墙拆 3 段）在转角闭环时会被天正自动合并并删除旧句柄，导致后续 `apron.create` 或门窗 `$ref` 失效报 `not a ModelSpace TDbWall`。
   - **标准配方**：一律采用 **“4 面连续外墙 → `wall.set_height(3000)` → `apron.create`（传 4 外墙句柄）→ 绘制内墙并设高 → 门窗创建前统一 `wall.find(point)` 动态获取最新分段句柄”**；可 100% 免疫天正自动合并或 T 型交墙拆分。
2. **三类对象“纸面 mm vs 模型 mm”比例换算铁律（`ACAD.DWT` `DIMSCALE=100`）**：
   - `annotation.mtext` / `annotation.text`：传**模型 mm**（1:100 图名 `600`、说明 `300`）；
   - 天正原生符号（`symbol.north_thumb_edit`、`TDbSymbElevation`、`TDbSymbSection`）：传**纸面 mm**（如 `radius=12, height=5` → 1:100 实际圆径 `2400 mm`）；
   - AutoCAD 原生标注（`dim.linear` / `dim.aligned`）：因 `ACAD.DWT` 预置 `DIMSCALE=100`，传 `text_height=300` 会二次放大为 `30,000 mm`（30 米巨字）撑爆 `ZoomExtents`！必须传纸面值（如 `3.0`）；且 `axis.annotate` 已自带双向轴间+总尺寸，切勿再用 `dim.linear` 重复叠加外围总尺寸。
3. **`stair.rect_create` 包围盒严丝合缝贴墙匹配原则**：
   - `stair.rect_create(width=1100, step_width=260, steps=18, height=3000)` 实测双跑总包围盒为 **`2560 × 3340 mm`**（双跑 1100 + 梯井 + 两侧梯梁边）。
   - 楼梯间开间须按 `2560 mm` 精确反算（如轴距 `2800 mm` 扣西外墙半厚 `120` + 东分户墙半厚 `100` → 净宽 **`2580 mm`**），将楼梯 `point` 贴紧西南内墙皮（误差仅 `10~20 mm`），严禁放在 `3600 mm` 大开间内悬空留死缝；北侧底层入户平台留深 `≥1500 mm`，户门距楼梯端部留 `≥400 mm` 缓冲。
4. **`step.create` 右手定则外推与无障碍平台净深（`GB 55038 §4.2.7`）**：
   - `TStep` 沿前两点向量**右手侧法向**生成踏步；北外墙外挑台阶须**自东向西**输入基线点（如 `[x_east, y_out] → [x_west, y_out] → [x_west, y_far]`），确保 `bounds` 严格落在室外（`Y ≥ y_out`）绝不向室内反凸；同时给足平台净深，保证外开疏散门扇开足不悬空扫过踏步（`≥1.50 m` 净深要求）。
5. **`symbol.elevation` 自动 Y 算标高、`dim.t20_three_line` 室外偏移与 `fire_zone.create` 文字避让**：
   - `symbol.elevation`（`TMElev`）当前无显式标高值参数，默认按 `Y / 1000` 自动计算并保留 5 位小数（如 `0.00000` / `-0.30000`），底层平面可将轴网基准下移使 `Y=0` 落入客厅内部、室外标高置于 `Y=-300` 空白处且避开尺寸线带；
   - `dim.t20_three_line`（`TDim3`）标注落位方向受穿墙点序影响，须严格落在**室外外墙与轴网尺寸线之间**，严禁落入室内压盖房间文字；
   - `fire_zone.create`（`TFireZoneCreate`）默认在分区质心标注文字，须通过合理布设房间名称拾取点（或将质心避开主房间文字位）防止压盖“起居室/餐厅”，且附注面积须与天正自动计算值一致。
6. **`axis.annotate` 零文档焦点陷阱与干净截屏纪律**：
   - AutoCAD 关闭全部文档处于 `0` 文档起始页后再 `document.new` 并立即跑 `axis.annotate`（`TMultAxisDim` 非模态键盘输入）易丢焦点触发 `unknown_outcome`；实操前须确保 AutoCAD 窗口处于**非最小化前台且已有活动文档**；
   - `ZoomExtents` 截屏前须将鼠标指针移至屏幕角落（如 `(10, 10)`），防止 AutoCAD 实体悬停属性浮窗遮挡图纸。
7. **`opening.create` 角部门垛吸附红线（`≥200 mm`）与门开启朝向实测核验**：
   - 天正 `TGDOOR` 在墙角附近存在角部门垛自动吸附（实测门边距内墙角仅 `130 mm` 时插入点偏移 `2.8 mm`，超出 `verify_opening_dxf` 像素容差触发 `unknown_outcome`）；**门洞边缘距垂直相交内墙皮必须预留 `≥200 mm` 门垛**；
   - `TGDOOR` 默认开启朝向取决于点击相对视口的位置，须以实测 `GetBoundingBox` 判断真实门扇开启侧（而非仅看 DXF `swing_point` 标注点），按需调用 `opening.mirror(direction="inside_outside")` 精确翻转。
8. **规律 10（`stair.rect_create` 朝向铁律）**：
   - `rotation_deg = 0` 时首跑起跑端（含“上/下”方向文字）位于 `-Y`（南侧），中间休息平台位于 `+Y`（北侧）。
   - 当楼梯间底层入口平台位于北侧时，**必须使用 `rotation_deg = 180`**（`stair.rect_create` 先绕原点旋转再将旋转后 `bounding_box_min` 对齐 `point`，因此 `point` 坐标保持贴紧西南内墙皮即可），确保首跑起跑端与“上/下”字朝向入口大厅、休息平台贴紧对侧实墙，杜绝“楼梯背对入口撞死在隔墙上”及“上/下”字溢出墙外。
9. **规律 11（`step.create` 顶部平台净深算式与 `GB 55038 §4.2.7-3` 强条）**：
   - `TDbStep` 顶部平平台净深 = `总挑出深度 - (StepNum × StepWidth)`（注：真机实测 T20 默认 `TStep` 忽略第 3 点深度，固定沿 `p1→p2` 右手侧生成总深 `1800 mm` 开口 U 形三面台阶 = `1200 mm` 内置平台 + `2 × 300 = 600 mm` 踏面，3 步高差 `300 mm`）。
   - 凡配外开疏散/入户门，顶部平平台必须严格满足 **`≥ 门宽 + 1500 mm`**（`GB 55038-2025 §4.2.7-3` 强条：从门扇开启最远点至平台边缘 `≥1.50 m`），严禁平台短于门宽导致门扇甩出平台压在踏步上；当所需平台净深超过 `TStep` 默认 `1200 mm` 时，可将 `step.create` 基线外移 `L_ext = 目标平台净深 - 1200 mm`，并在 `STAIR` 层用 6 条与踏步边线对齐的直线无缝续接至外墙皮，同时避让北侧 `axis.annotate` 内道尺寸线。
