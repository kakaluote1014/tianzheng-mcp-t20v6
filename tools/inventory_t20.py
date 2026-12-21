"""Build a reproducible command inventory from an installed T20 options file."""

import argparse
import csv
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path


# Mark only commands with an explicit adapter mapping. The evidence field is
# limited to the measured path, not every mode of that command.
MAPPINGS = {
    "tgwall": ("wall.create", "本机实测", "东坪 F1 墙体与接墙分段"),
    "tkatana": ("wall.split", "本机实测", "带门宿主墙切割"),
    "tgcolumn": ("column.create", "本机实测", "矩形柱面板"),
    "topening": ("opening.create", "相关入口部分覆盖", "普通门窗使用 TGDOOR / TGWINDOW"),
    "tgdoor": ("opening.create", "本机实测", "普通门"),
    "tgwindow": ("opening.create", "本机实测", "普通窗"),
    "tslab": ("slab.create", "本机实测", "矩形楼板及矩形洞口"),
    "trstair": ("stair.rect_create", "本机实测", "对称双跑梯"),
    "tlstair": ("stair.create", "本机实测", "直线梯段，无剖断与双剖断，非默认标高及保存重开"),
    "tsloperoof": ("roof.create", "已注册待实测", "边界消费及几何待核对"),
    "tstep": ("step.create", "本机实测", "矩形单面普通台阶，非默认参数及保存重开"),
    "tascent": ("ramp.create", "本机实测", "单跑直坡道，两侧放坡和防滑条，非默认参数及保存重开"),
    "tmelev": ("elevation.create", "本机实测", "建筑平面手工固定标高，零、正、负值保存重开及 PDF"),
}


def inventory(xml_path):
    commands = {}
    for group in ET.parse(xml_path).getroot().iter():
        if not group.get("cmdname"):
            continue
        entries = group.get("cmdname").split()
        aliases = (group.text or "").split()
        labels = group.get("comment", "").split()
        for index, command in enumerate(entries):
            key = command.casefold()
            row = commands.setdefault(key, {"command": command, "groups": set(),
                                            "labels": set(), "aliases": set()})
            row["groups"].add(group.get("name", ""))
            # Applying positional labels only to complete lists avoids pairing
            # a shifted label with the wrong command.
            if len(labels) == len(entries) and labels[index] != "无":
                row["labels"].add(labels[index])
            if len(aliases) == len(entries) and aliases[index] != command:
                row["aliases"].add(aliases[index])
    for command, row in sorted(commands.items()):
        op, status, scope = MAPPINGS.get(command, ("", "待盘点", ""))
        groups = row["groups"]
        if not op and groups == {"ACAD"}:
            status = "AutoCAD 基础命令"
        yield {"命令": row["command"], "分类": "、".join(sorted(groups)),
               "名称": "、".join(sorted(row["labels"])), "别名": "、".join(sorted(row["aliases"])),
               "MCP 操作": op, "状态": status, "验证范围": scope}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("options_xml", type=Path)
    parser.add_argument("output_csv", type=Path)
    args = parser.parse_args()
    rows = list(inventory(args.options_xml))
    if not rows:
        parser.error("命令表为空")
    with args.output_csv.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} 个命令", dict(Counter(row["状态"] for row in rows)))


if __name__ == "__main__":
    main()
