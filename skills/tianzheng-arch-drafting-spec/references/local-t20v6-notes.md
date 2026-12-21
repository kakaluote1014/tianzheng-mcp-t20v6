# 天正 T20 V6.0 本机补充

本 Skill 与 Planora 解耦，可独立用于所有项目的建筑制图与审图任务。离线规范检索和自检无需启动 CAD。

## 环境与连接

上游 [天正 MCP 映射](tianzheng-mcp-mapping.md) 以 AutoCAD 2024 + T20 V9 为基线。本机使用 AutoCAD 2020（23.1s）+ 天正 T20 V6.0。因外部 COM 故障，改用进程内 C# 桥接。启动 `D:\603\TGStart.exe` 后，在 CAD 中用 `_NETLOAD` 加载 `TzBridgeAutoCAD2020.dll`，连接地址为 `127.0.0.1:8210`。

## 本机实测记录

以下依据使用者提供的既有实测结果整理，本次离线安装未复测 CAD。

| 任务 | 本机接口或命令 | 与上游映射的关系 |
| --- | --- | --- |
| 坡道 | `ramp.create`（`TAscent`） | 本机补充 |
| 楼梯 | `stair.create`（`TLStair`） | 本机补充 |
| 标高 | `elevation.create`，手工定值 | 上游列为 `symbol.elevation` |
| 插入图框 | `TTitleFrame`，快捷命令 `CRTK` | 本机命令记录 |
| 门窗翻转 | 内外 `TMirWinIO`、左右 `TMirWinLR` | 与上游 `opening.mirror` 映射一致 |

升级时单独保留本文件，上游 `SKILL.md` 与 `data/` 保持原样。