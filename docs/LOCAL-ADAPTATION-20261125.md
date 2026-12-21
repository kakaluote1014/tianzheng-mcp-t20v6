# 本机 AutoCAD 2020 + 天正 T20 V6.0 进程内桥接适配验收记录（2026-11-25）

上游基线：`aifulai348-star/tianzheng-mcp @ cef75cf`（原面向 AutoCAD 2024 + 天正 T20 V9，外部 `win32com`）。

## 1. 最终架构（路线 C：零外部 COM 的 `.NET` 进程内桥接）

因本机 AutoCAD 2020 跨进程 COM 服务端存在 `TYPE_E_CANTLOADLIBRARY (-2147312566)` 故障，改为**完全绕开外部 COM** 的进程内桥接路线，同时保留 `tianzheng-mcp` 的完整安全队列与引擎层：

- **C# 进程内桥接**：`bridge/TzBridge.AutoCAD2020/` → `dist/TzBridgeAutoCAD2020.dll`（`v0.2.0`，`.NET 4.8 x64`，离线 NuGet 构建，0 警告 0 错误）
  - 独立端口：`127.0.0.1:8210`（与原 `Desktop\CAD MCP` 的 `8200` 完全隔离，原项目零改动）
  - 独立命令：`TZBRIDGE_START`、`TZBRIDGE_STOP`、`TZBRIDGE_STATUS`
  - 核心机制：`AcApp.Idle` 主线程队列 + `doc.LockDocument()` + 进程内 `acdbEntGet` 直读 DXF 组码与 `330` 宿主 + 进程内 `Entity.AcadObject` 属性读写 + `SideDatabase` 零闪屏只读回读
- **Python 后端**：`tz_mcp/native_cad.py`（通过 `local.config.json` 的 `"backend": "native_bridge"` 启用），无缝兼容原 9 个 MCP 工具、SQLite 幂等队列、`$ref` 上下文、看门狗/人工确认与 `panel.py`

## 2. 本机真机实测结果（AutoCAD 2020 `23.1s` + 天正 T20 V6.0）

上游 `tianzheng-mcp` 中全部 **19 项已实机验证操作**，在本机 AutoCAD 2020 + 天正 T20 V6.0 上已**全部真机跑通并完成保存/重开/只读回读核验**：

- 非面板 16 步联调证据：`_tmp/native_v02_smoke.json`（**16/16 步 `succeeded`**，产物 `outputs/native-v02-*.dwg`）
- 单墙与 `entity.get` 证据：`_tmp/native_wall_smoke.json`（**9/9 步 `succeeded`**）
- 面板与点选 13 步联调证据：`_tmp/native_panel_smoke.json`（**13/13 步 `succeeded`**，产物 `outputs/native-panel-20261125-203440.dwg`）

| 能力 | 本机真机状态 | 实测证据 / T20 V6 适配要点 |
|---|---|---|
| `system_diagnose` / `doctor` | ✅ 已真机验证 | 直连 `127.0.0.1:8210`，识别 `23.1s (LMS Tech)` 与全部 28 个 `tch_*.arx`（`tianzheng_loaded: true`） |
| `document.new / save / reopen / close` | ✅ 已真机验证 | 模板 `D:/603/sys23x64/ACAD.DWT`；保存/重开后句柄与几何一致，关闭无残留 |
| `document.list / document.readback` | ✅ 已真机验证 | 进程内 `SideDatabase` 零闪屏只读加载，发现全部对象并按 handle 精准回读 |
| `entity.get / entity.verify` | ✅ 已真机验证 | 进程内直读 `TCH_WALL`/`TCH_COLUMN`/`TCH_OPENING`/`TCH_SLAB`/`TCH_RECTSTAIR` 几何与属性 |
| `wall.create`（含 4 墙闭合 + 自定义墙厚） | ✅ 已真机验证 | 4 面 240mm 厚（`LeftWidth=120, RightWidth=120`）围合墙 `35E–361`；修复 T20 V6 第 4 墙闭合后空回车重复命令问题（改用 `OSMODE=0` + `cancel_command`） |
| `wall.find` | ✅ 已真机验证 | `[3000, 0]` 唯一命中南墙 `35E` |
| `polyline.create` / `annotation.text` | ✅ 已真机验证 | 闭合多段线 `362`、单行文字 `363` |
| `slab.create` | ✅ 已真机验证 | 带矩形洞口 120mm 厚 `TDbSlab`（`366`），边界/洞口消耗与厚度校验通过 |
| `stair.rect_create` | ✅ 已真机验证 | `TDbRectStair`（`367`），适配 T20 V6 两跑对称（无 `StairWidth2`）及 `StepTotalNum` 写入后按 `StairHeight / StepHeight` 回读核验（实改 18 步、宽 1100mm、高 3000mm、定位 `[8000, 0]`） |
| `column.create`（`TGColumn` 面板） | ✅ 已真机验证 | `TDbColumn`（`360`），非默认尺寸 `700×500×3200` 经面板键盘改参落位，DXF 顶点/插点/高度/`flags=[1,60,0]` 通过；适配 AutoCAD 2020 MDI 视图探测与 `SCREENSIZE` 滚动条画布裁剪 |
| `column.move` | ✅ 已真机验证 | `360` 平移 `[+500, 0]`，DXF `10/11` 全顶点同步平移校验通过 |
| `opening.create`（`TGDOOR` / `TGWINDOW`） | ✅ 已真机验证 | 普通门 `3D5`（`900×2100`，宿主 `35E`，`HoleArea 0.00 -> 1.89`）与普通窗 `40F`（`1200×1500`，窗台 `900`，宿主 `35F`，`HoleArea 0.00 -> 1.80`）；适配 T20 V6 门窗尺寸行 40px 单 Edit 布局与落点局部缩放 |
| `opening.move` | ✅ 已真机验证 | 普通门 `3D5` 沿宿主墙 `35E` 平移 `[+600, 0]`，DXF `10/40/41/50/330` 与 `HoleArea=1.89` 一致 |
| `wall.split`（`墙体 -> 墙体切割`） | ✅ 已真机验证 | T20 屏幕菜单派发，在 `[4500, 0]` 处切割带门墙 `35E`，实际切缝 `4500.54mm`（误差 `0.54mm`），新墙 `410` + 切割线 `412`（`TCH_KATANA -> GlwKatana`），门 `3D5` 宿主 `35E` 与 `HoleArea=1.89` 完整保留并经保存/重开/只读回读核验 |
| `stair.create` / `roof.create` | ⚠️ 未验证（与上游一致） | 上游本身标注为 `unverified`，本机亦未实测 |

### 验证范围说明
- **离线单元测试**：`208/208` 全部通过（覆盖配置、安全边界、队列/看门狗、原生桥接环回 TCP、AutoCAD 2020 视口探测、T20 V6 门窗尺寸行与 `SCREENSIZE` 画布裁剪）。
- **边界限制**：带 Win32 面板/屏幕菜单的操作（`column.create`、`opening.create`、`wall.split`）需在正常桌面会话（非 UI 隔离沙箱）下运行，且执行期间保持 AutoCAD 窗口可见；其余 16 项操作经 localhost TCP `127.0.0.1:8210` 即可直接驱动。

## 3. 日常启动与复跑命令

1. 通过 `D:\603\TGStart.exe` 启动 AutoCAD 2020 + 天正 T20 V6；
2. 在 CAD 命令行 `_NETLOAD` 加载 `<REPO_ROOT>\dist\TzBridgeAutoCAD2020.dll`（自动监听 `127.0.0.1:8210`）；
3. 健康检查与回归实测（普通桌面 PowerShell）：
   ```powershell
   cd "<REPO_ROOT>"
   .\launch.cmd doctor
   python -X utf8 tools\probe_native.py multi-smoke
   python -X utf8 tools\probe_native.py panel-smoke
   ```
4. 全局 MCP 已写入并经真实 stdio 握手（`initialize` + `tools/list` + `system_diagnose`）验通：
   - Antigravity：`%USERPROFILE%\.gemini\config\mcp_config.json`（`tianzheng-local`）
   - Codex：`%USERPROFILE%\.codex\config.toml`（`[mcp_servers.tianzheng-local]`）

## 4. 东坪 F1 墙体分段复测

- 新墙的请求端点落在已有、无洞口的垂直相邻墙体上时，进程内后端根据实读墙厚和边界限定端点吸附范围。同一轴线的新分段必须连续且唯一。逐段回读指定墙厚。结果的 `effects.wall_span` 包含请求范围、实读范围、端点偏差和允许范围，供调用方复核合并后的墙体轮廓。
- 东坪 `F1_W6` 实机复现中，请求 Y=1080–8320 mm，天正返回 Y=1200–2400 mm、2400–8320 mm 两段，左右墙厚各 120 mm。起点偏移在结果中显式记录。
- 绘制相交墙后，既有墙对象会被天正进一步分段。门窗应先用 `wall.find` 以洞口位置解析当前唯一宿主，再调用 `opening.create`。
- 门窗命令前的首次视图焦点校验失败时，返回 `Opening command not sent`，该步记为 `failed`。面板输入开始后的失败仍按原有规则标记不确定结果。
