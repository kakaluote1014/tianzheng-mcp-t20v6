#!/usr/bin/env python3
"""
统一天正建筑规范制图 0-Token 跨 4 规范条款与参数表查询 CLI。
同时检索：
  - 18J811-1 《建筑设计防火规范》图示（GB 50016-2014 2018年版）：313 条款 + 49 张表
  - GB 50352-2019 《民用建筑设计统一标准》：269 条款 + 7 张合并规范表
  - GB 55038-2025 《住宅项目规范》（全文强制，2025-05-01实施）：122 条款 + 10 张规范表
  - 09J801 《民用建筑工程建筑施工图设计深度图样》：26 深度/样图条目 + 54 电子书签 + 10 张深度样例表

用法示例（跨平台统一推荐 python -X utf8；macOS/Linux 可使用 python3 -X utf8）：
  python -X utf8 scripts/code_lookup.py --keyword 门 开启
  python -X utf8 scripts/code_lookup.py --std gb55038 --keyword 电梯
  python -X utf8 scripts/code_lookup.py --std residential --keyword 层高
  python -X utf8 scripts/code_lookup.py --std 09j801 --keyword 平面图 标注
  python -X utf8 scripts/code_lookup.py --std depth --keyword 门窗表
  python -X utf8 scripts/code_lookup.py --clause 4.1.2 --std gb55038
  python -X utf8 scripts/code_lookup.py --clause 5.5.17 --std 18j811 --json
  python -X utf8 scripts/code_lookup.py --clause 6.11.9 --std gb50352 --json
  python -X utf8 scripts/code_lookup.py --canonical "GB 55038-2025@2025#4.2.7(3)"
  python -X utf8 scripts/code_lookup.py --table 6.8.10
  python -X utf8 scripts/code_lookup.py --list-tables
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

if __package__:
    from .rule_match import load_source_catalog, read_object, rule_provenance
else:
    from rule_match import load_source_catalog, read_object, rule_provenance

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

SKILL_ROOT = Path(__file__).resolve().parent.parent

STD_ALIASES: Dict[str, str] = {
    "18j811": "18j811",
    "gb50352": "gb50352",
    "gb55038": "gb55038",
    "residential": "gb55038",
    "09j801": "09j801",
    "depth": "09j801",
}

STANDARDS: Dict[str, Dict[str, Any]] = {
    "18j811": {
        "id": "18j811",
        "code_short": "18J811-1",
        "label": "18J811-1 / GB 50016-2014(2018)",
        "index_path": SKILL_ROOT / "data" / "gb50016_18j811_index.json",
        "table_rel_dir": "references/fire/tables",
        "page_sub_label": "图集页",
        "page_sub_key": "atlas_pages",
        "default_notice": "原条文源自 18J811-1（GB 50016-2014 2018年版），正式施工图强条审查须同步核对 GB 55037-2022。",
    },
    "gb50352": {
        "id": "gb50352",
        "code_short": "GB 50352-2019",
        "label": "GB 50352-2019 民用建筑设计统一标准",
        "index_path": SKILL_ROOT / "data" / "gb50352_index.json",
        "table_rel_dir": "references/civil/tables",
        "page_sub_label": "标准页",
        "page_sub_key": "std_pages",
        "default_notice": "原条文源自 GB 50352-2019，正式施工图强条审查须同步核对 GB 55031-2022 / GB 55019-2021 / GB 55037-2022；住宅项目须按 GB 55038-2025 执行。",
    },
    "gb55038": {
        "id": "gb55038",
        "code_short": "GB 55038-2025",
        "label": "GB 55038-2025 住宅项目规范（全文强制）",
        "index_path": SKILL_ROOT / "data" / "gb55038_residential_index.json",
        "table_rel_dir": "references/residential/tables",
        "page_sub_label": "印刷页",
        "page_sub_key": "std_pages",
        "default_notice": "现行全文强制性国家标准（2025-05-01实施）：住宅项目与旧规范（含 GB 50352-2019）不一致时一律以本规范为准。",
    },
    "09j801": {
        "id": "09j801",
        "code_short": "09J801",
        "label": "09J801 民用建筑工程建筑施工图设计深度图样",
        "index_path": SKILL_ROOT / "data" / "09j801_depth_index.json",
        "table_rel_dir": "references/drafting-depth/tables",
        "page_sub_label": "图集页",
        "page_sub_key": "atlas_pages",
        "default_notice": "图面深度表达基准源自 09J801（GJBT-1117）；涉及防火/节能/住宅强条指标须同步执行现行通用与项目规范。",
    },
}


def selected_std_ids(std_arg: str) -> List[str]:
    key = std_arg.strip().lower()
    if key == "all":
        return ["18j811", "gb50352", "gb55038", "09j801"]
    return [STD_ALIASES[key]]


def load_std(std_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    meta = STANDARDS[std_id]
    p: Path = meta["index_path"]
    if not p.exists():
        raise FileNotFoundError(f"Index not found for {std_id}: {p}")
    return meta, json.loads(p.read_text(encoding="utf-8"))


def canonical_id(source: dict, clause: str) -> str:
    return f"{source['standard_code']}@{source['version']}#{clause}"


def registered_sources(catalog: dict) -> list[dict]:
    return [source for source in catalog["local_sources"]
            if source["source_id"] == source["canonical_source_id"]]


def source_summary(source: dict) -> dict:
    return {
        "source_id": source["source_id"],
        "standard_code": source["standard_code"],
        "version": source["version"],
        "standard_title": source["standard_title"],
        "status": source["status"],
        "file": source.get("file", {}).get("relative_path"),
        "sha256": source.get("file", {}).get("sha256"),
    }


def exact_tables(data: dict, clause: str, filenames=()) -> list[dict]:
    return [table for table in data.get("tables", [])
            if table["filename"] in filenames
            or clause in (table.get("clause", "").upper(), table.get("table_id", "").upper())]


def numbered_item(text: str, number: str) -> str | None:
    markers = list(re.finditer(r"(?:^|(?<=[。；：]))[ \t]*(\d+)[ \t]+", text, re.MULTILINE))
    for index, marker in enumerate(markers):
        if marker[1] == number:
            end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
            return text[marker.end():end].strip()
    return None


def mandatory_clause_text(verified: dict, clause: str, subclause: str | None) -> dict:
    for suffix in ("", "_key", "_lead"):
        body = verified.get(clause + suffix)
        if not isinstance(body, str):
            continue
        if subclause:
            item = numbered_item(body, subclause)
            if item:
                return {"text": item, "text_scope": "numbered_item", "subclause": subclause}
        elif suffix:
            return {"text": body, "text_scope": "clause_excerpt"}
    if subclause is not None:
        return {}
    for key, body in verified.items():
        clauses = key.split("_")
        if len(clauses) < 2 or clause not in clauses or not isinstance(body, str):
            continue
        headings = "|".join(map(re.escape, clauses))
        starts = list(re.finditer(rf"(?<![\d.])({headings})(?:-({headings}))?(?=\s)", body))
        for index, marker in enumerate(starts):
            first, last = marker.groups()
            covered = clauses[clauses.index(first):clauses.index(last) + 1] if last else [first]
            if clause not in covered:
                continue
            end = starts[index + 1].start() if index + 1 < len(starts) else len(body)
            summary = body[marker.end():end].strip()
            if len(covered) == 1:
                return {"text": summary, "text_scope": "clause_summary"}
            return {"text": summary, "text_scope": "group_summary", "verified_clause_group": covered}
        return {"text": body, "text_scope": "group_summary", "verified_clause_group": clauses}
    return {}


def cmd_canonical(std_ids: list[str], query: str, as_json: bool, show_table: bool) -> int:
    match = re.fullmatch(r"([^@#()]+)@([^@#()\s]+)#([\w.-]+)(?:\(([\w.-]+)\))?", query.strip())
    if not match:
        print("应使用 规范编号@版本#条款(款号)，款号可省略。", file=sys.stderr)
        return 2
    code, version, clause, subclause = match.groups()
    code = " ".join(code.upper().split())
    clause = clause.upper()
    catalog = load_source_catalog()
    source = next((entry for entry in registered_sources(catalog) + catalog["missing_sources"]
                   if (entry["standard_code"].upper(), entry["version"]) == (code, version)), None)
    lookup_id = f"{code}@{version}#{clause}" + (f"({subclause})" if subclause else "")
    indexed = {STANDARDS[sid]["index_path"].relative_to(SKILL_ROOT).as_posix(): sid for sid in std_ids}
    result = {"canonical_id": lookup_id, "status": "not_found"}
    if source is not None:
        result["source"] = source_summary(source)
        index_path = source.get("indexed_in_legacy_skill")
        if source["status"] == "missing_local_source":
            result["status"] = "pending_source_verification"
        elif len(std_ids) == len(STANDARDS) or index_path in indexed:
            parent_id = canonical_id(source, clause)
            mandatory_general_code = source.get("doc_type") == "mandatory_national_general_code"
            reference_card = None
            for path in sorted((SKILL_ROOT / "data" / "clauses").glob("*.json")):
                card = read_object(path)
                if card.get("source_id") != source["source_id"]:
                    continue
                owns_parent = card.get("canonical_id") == parent_id
                subclauses = card.get("subclauses", []) if owns_parent else []
                verified = {}
                for field in ("verified_items", "verified_clauses"):
                    entries = card.get(field, {})
                    if isinstance(entries, dict):
                        verified.update({item: value for item, value in entries.items()
                                         if isinstance(item, str) and item[:1].isdigit()})
                if subclause is None:
                    body = card.get("full_text_verbatim") if owns_parent else None
                    if body is None and (owns_parent or parent_id in card.get("related_canonical_ids", [])):
                        items = {item: content for item, content in verified.items()
                                 if item == clause or item.startswith((clause + "(", clause + "-"))}
                        if items:
                            body = "\n".join(f"{item} {content}" for item, content in items.items())
                    if body is None:
                        details = mandatory_clause_text(verified, clause, None) if mandatory_general_code else {}
                        if not details:
                            if mandatory_general_code and parent_id in card.get("related_canonical_ids", []):
                                reference_card = path, card
                            continue
                        result.update(details)
                        body = details["text"]
                    result.update(card["page_anchor"], text=body)
                    if subclauses:
                        result["subclauses"] = subclauses
                    if "rule_ids" in card:
                        result["rule_ids"] = card["rule_ids"]
                else:
                    sub = next((entry for entry in subclauses
                                if (entry["canonical_id"], entry["subclause"]) == (lookup_id, subclause)), None)
                    if sub is not None:
                        result.update(sub)
                    elif (item := verified.get(f"{clause}({subclause})")) is not None:
                        result.update(card["page_anchor"], subclause=subclause, text=item)
                    else:
                        details = mandatory_clause_text(verified, clause, subclause) if mandatory_general_code else {}
                        if not details:
                            if mandatory_general_code and lookup_id in card.get("related_canonical_ids", []):
                                reference_card = path, card
                            continue
                        result.update(card["page_anchor"], **details)
                result.setdefault("printed_pages", result.get("atlas_pages", []))
                result.update(status=card["status"], kind="clause_card",
                              record_path=path.relative_to(SKILL_ROOT).as_posix())
                break

            if result["status"] == "not_found" and reference_card:
                path, card = reference_card
                result.update(card["page_anchor"], status=card["status"], kind="clause_card",
                              text_scope="reference_only", record_path=path.relative_to(SKILL_ROOT).as_posix())
                result.setdefault("printed_pages", result.get("atlas_pages", []))

            if subclause is None and index_path in indexed:
                meta, data = load_std(indexed[index_path])
                legacy = next((item for item in data.get("clauses", [])
                               if item["clause"].upper() == clause), None)
                tables = exact_tables(data, clause, legacy.get("tables", []) if legacy else ())
                if result["status"] == "not_found" and (legacy or tables):
                    anchor = legacy or tables[0]
                    result.update(status="found", kind="legacy_clause" if legacy else "legacy_table",
                                  record_path=index_path, pdf_pages=anchor["pdf_pages"],
                                  printed_pages=anchor.get(meta["page_sub_key"], []))
                    if legacy:
                        result["text"] = legacy["text"]
                if tables:
                    result["related_tables"] = [
                        {**table, "path": f"{meta['table_rel_dir']}/{table['filename']}"}
                        for table in tables
                    ]
                    if show_table:
                        result["table_contents"] = {
                            table["filename"]: read_table_text(meta, table["filename"]) for table in tables
                        }
    found = "kind" in result
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif found:
        print(f"{lookup_id} | PDF {result['pdf_pages']} | 原刊页 {result['printed_pages']} | {result['status']}")
        print(result["source"]["file"])
        if result.get("text_scope") == "reference_only":
            print("条文卡已登记该引用，原页见上方锚点。")
        if result.get("text_scope") == "group_summary":
            print("条文组摘要 " + " / ".join(result["verified_clause_group"]))
        if result.get("text_scope") in {"clause_excerpt", "clause_summary"}:
            print("条文摘录" if result["text_scope"] == "clause_excerpt" else "条文摘要")
        if "text" in result:
            print(result["text"])
        for table in result.get("related_tables", []):
            print(f"- {table['title']} | {table['path']}")
            if show_table:
                print(result["table_contents"][table["filename"]].strip())
    elif result["status"] == "pending_source_verification":
        print(f"{lookup_id} | pending_source_verification | 本地缺少规范原件")
    else:
        print(f"未命中 {lookup_id}")
    return 0 if found else 1


def cmd_rule(query: str, as_json: bool) -> int:
    rule_id = query.strip().upper()
    for path in sorted((SKILL_ROOT / "data" / "rules").glob("*.json")):
        rule = read_object(path)
        if rule.get("rule_id") != rule_id:
            continue
        result = {
            **rule_provenance(rule),
            "title": rule["title"],
            "operator": rule.get("operator"),
            "threshold": rule.get("threshold", rule.get("thresholds", rule.get("thresholds_by_door_type"))),
            "unit": rule.get("measurement", {}).get("unit"),
            "evidence_required": rule["evidence_required"],
            "cross_standard_verification": rule.get("cross_standard_verification", {}),
        }
        if result["threshold"] is None and "measurement" in rule:
            result["threshold"] = {key: value for key, value in rule["measurement"].items()
                                   if key not in {"unit", "cad_model_conversion"}} or None
        if as_json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"{rule_id} | {result['status']} | {result['title']}")
            print(f"{result['canonical_clause_id']} | PDF {result['pdf_pages']} | 印刷页 {result['printed_pages']}")
            threshold = result["threshold"]
            if threshold is not None:
                print(" ".join(filter(None, (result["operator"], json.dumps(threshold, ensure_ascii=False),
                                             result["unit"]))))
            print(" / ".join(result["evidence_required"]))
            for source in result.get("sources", []):
                print(f"- {source['doc_code']}@{source['version']} {source['clause']} | "
                      f"PDF {source['pdf_pages']} | 原刊页 {source.get('printed_pages', source.get('atlas_pages', []))}")
            for ref in result.get("clause_card_refs", [result.get("clause_card_ref")]):
                if ref:
                    print(ref)
        return 0
    print(json.dumps({"rule_id": rule_id, "status": "not_found"}, ensure_ascii=False)
          if as_json else f"未命中规则 {rule_id}")
    return 1


def format_pages(meta: Dict[str, Any], item: Dict[str, Any]) -> str:
    pdf_pages = item.get("pdf_pages", [])
    sub_pages = item.get(meta["page_sub_key"], [])
    code_short = meta["code_short"]
    if not pdf_pages:
        return f"{code_short} 未知页码"
    p_str = f"p.{pdf_pages[0]}" if len(pdf_pages) == 1 else f"p.{pdf_pages[0]}-{pdf_pages[-1]}"
    if sub_pages:
        s_str = sub_pages[0] if len(sub_pages) == 1 else f"{sub_pages[0]}-{sub_pages[-1]}"
        if meta["id"] == "09j801":
            return f"{code_short} {p_str}"
        return f"{code_short} {p_str}（{meta['page_sub_label']} {s_str}）"
    return f"{code_short} {p_str}"


def read_table_text(meta: Dict[str, Any], filename: str) -> str:
    p = SKILL_ROOT / meta["table_rel_dir"] / filename
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def tokenize(args_list: List[str]) -> List[str]:
    tokens: List[str] = []
    for part in args_list:
        for tok in part.strip().split():
            if tok:
                tokens.append(tok.lower())
    return tokens


def cmd_list_tables(std_ids: List[str], as_json: bool) -> int:
    all_out: Dict[str, Any] = {}
    total = 0
    for sid in std_ids:
        meta, data = load_std(sid)
        tables = data.get("tables", [])
        total += len(tables)
        all_out[sid] = {
            "label": meta["label"],
            "table_dir": meta["table_rel_dir"],
            "count": len(tables),
            "tables": tables,
        }
    if as_json:
        print(json.dumps({"total_tables": total, "standards": all_out}, ensure_ascii=False, indent=2))
        return 0
    print(f"共收录 {total} 张零幻觉直抽规范参数与深度样例表：\n")
    for sid in std_ids:
        meta, data = load_std(sid)
        tables = data.get("tables", [])
        print(f"### [{sid}] {meta['label']}（{len(tables)} 张，目录：`{meta['table_rel_dir']}/`）")
        for t in tables:
            pages = format_pages(meta, t)
            print(f"- `{meta['table_rel_dir']}/{t['filename']}` | §{t.get('clause') or '-'} | {pages} | {t['title']}")
        print()
    return 0


def cmd_clause(std_ids: List[str], query: str, as_json: bool, show_table: bool) -> int:
    q = query.strip().lstrip("§第").rstrip("条").upper()
    results_by_std: List[Dict[str, Any]] = []
    total_hits = 0

    for sid in std_ids:
        meta, data = load_std(sid)
        clauses = data.get("clauses", [])
        exact = [c for c in clauses if c["clause"].upper() == q]
        matches = exact if exact else [
            c for c in clauses
            if c["clause"].upper().startswith(q + ".") or c["clause"].upper().startswith(q + "-") or c["clause"].upper().startswith(q)
        ]
        table_map = {t["filename"]: t for t in data.get("tables", [])}
        extra_tables = [
            t for t in data.get("tables", [])
            if (t.get("clause", "").upper() == q or t.get("table_id", "").upper().startswith(q))
        ]
        if matches or extra_tables:
            total_hits += len(matches) + (0 if matches else len(extra_tables))
            results_by_std.append({
                "meta": meta,
                "data": data,
                "exact": bool(exact),
                "matches": matches,
                "table_map": table_map,
                "extra_tables": extra_tables,
            })

    ambiguity = {}
    if len(results_by_std) > 1:
        sources_by_index = {source["indexed_in_legacy_skill"]: source
                            for source in registered_sources(load_source_catalog())
                            if source.get("indexed_in_legacy_skill")}
        ids = set()
        for entry in results_by_std:
            index_path = entry["meta"]["index_path"].relative_to(SKILL_ROOT).as_posix()
            source = sources_by_index[index_path]
            ids.update(canonical_id(source, item["clause"]) for item in entry["matches"])
            ids.update(canonical_id(source, table.get("clause") or table["table_id"])
                       for table in entry["extra_tables"])
        ambiguity = {"ambiguous": True, "canonical_ids": sorted(ids)}

    if as_json:
        payload_stds = []
        for entry in results_by_std:
            meta = entry["meta"]
            out_clauses = []
            for c in entry["matches"]:
                item = dict(c)
                item["standard_id"] = meta["id"]
                item["table_paths"] = [f"{meta['table_rel_dir']}/{fn}" for fn in c.get("tables", [])]
                if show_table or entry["exact"]:
                    item["table_contents"] = {fn: read_table_text(meta, fn) for fn in c.get("tables", [])}
                out_clauses.append(item)
            payload_stds.append({
                "standard_id": meta["id"],
                "standard_label": meta["label"],
                "matched_clauses": len(out_clauses),
                "clauses": out_clauses,
                "related_tables": entry["extra_tables"],
                "superseding_notice": entry["data"].get("source", {}).get("superseding_notice", ""),
            })
        print(json.dumps({
            "query": query,
            "std_filter": std_ids,
            "total_matched": total_hits,
            "results": payload_stds,
            **ambiguity,
        }, ensure_ascii=False, indent=2))
        return 0 if total_hits else 1

    if not results_by_std:
        print(f"未在规范索引（{', '.join(std_ids)}）中命中条款 `{query}`。建议尝试 `--keyword <关键词>` 或 `--chapter <章号>`。")
        return 1

    if ambiguity:
        print("跨规范歧义。同一条款号命中多个规范，请用 --canonical 精确查询。")
        for identifier in ambiguity["canonical_ids"]:
            print(f"- {identifier}")
        print()

    for entry in results_by_std:
        meta = entry["meta"]
        table_map = entry["table_map"]
        extra_tables = entry["extra_tables"]
        print(f"# [{meta['id']}] {meta['label']}")
        for c in entry["matches"]:
            sec_str = f" · {c['section_title']}" if c.get("section_title") else ""
            mand_tag = " [全文强制]" if c.get("mandatory") else ""
            print(f"## §{c['clause']}（第{c['chapter']}章 {c['chapter_title']}{sec_str}）{mand_tag}")
            print(f"- **原规范溯源**：{format_pages(meta, c)}")
            if c.get("bookmark_title"):
                print(f"- **电子书签/样图**：{c['bookmark_title']}")
            if c.get("overrides_gb50352") and c.get("override_note"):
                print(f"- **[对 GB 50352-2019 升级/覆写]**：{c['override_note']}")
            if c.get("superseded_check"):
                print(f"- **[现行强条复核提醒]**：{c['superseded_note']}")
            else:
                print(f"- **时效提示**：{meta['default_notice']}")
            print(f"- **条文/深度内容**：\n{c['text']}")
            t_list = list(c.get("tables", []))
            for et in extra_tables:
                if et["filename"] not in t_list and et.get("clause", "").upper() == c["clause"].upper():
                    t_list.append(et["filename"])
            if t_list:
                print("- **关联参数表**：")
                for fn in t_list:
                    tmeta = table_map.get(fn, {})
                    print(f"  - `{meta['table_rel_dir']}/{fn}` ({tmeta.get('title', fn)})")
                    if show_table or entry["exact"]:
                        print("\n" + read_table_text(meta, fn).strip() + "\n")
            print()
        if not entry["matches"] and extra_tables:
            for et in extra_tables:
                print(read_table_text(meta, et["filename"]).strip())
                print()
    return 0


def cmd_table(std_ids: List[str], query_parts: List[str], as_json: bool) -> int:
    tokens = tokenize(query_parts)
    query_str = " ".join(query_parts)
    hits: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []

    for sid in std_ids:
        meta, data = load_std(sid)
        for t in data.get("tables", []):
            hay = " ".join([
                t.get("filename", ""),
                t.get("table_id", ""),
                t.get("title", ""),
                t.get("clause", ""),
            ]).lower()
            body = read_table_text(meta, t["filename"])
            if all(tok in hay or tok in body.lower() for tok in tokens):
                hits.append((meta, t, body))

    if as_json:
        print(json.dumps({
            "query": query_str,
            "std_filter": std_ids,
            "count": len(hits),
            "tables": [
                {
                    **t,
                    "standard_id": meta["id"],
                    "path": f"{meta['table_rel_dir']}/{t['filename']}",
                    "content": body,
                }
                for meta, t, body in hits
            ],
        }, ensure_ascii=False, indent=2))
        return 0 if hits else 1

    if not hits:
        print(f"未命中包含 `{query_str}` 的参数表。可用 `--list-tables` 查看全部参数表。")
        return 1

    print(f"命中 {len(hits)} 张参数表（查询：`{query_str}`）：\n")
    for meta, t, body in hits[:6]:
        print(f"<!-- [{meta['id']}] File: {meta['table_rel_dir']}/{t['filename']} -->")
        print(body.strip())
        print("\n" + "=" * 60 + "\n")
    if len(hits) > 6:
        print(f"（另有 {len(hits) - 6} 张表命中，请细化关键词或加 `--json` 查看全部）")
    return 0


def cmd_chapter(std_ids: List[str], chapter: str, limit: int, as_json: bool) -> int:
    ch = chapter.strip().upper().lstrip("第").rstrip("章")
    out_stds = []
    for sid in std_ids:
        meta, data = load_std(sid)
        clauses = [c for c in data.get("clauses", []) if c["chapter"].upper() == ch]
        tables = [
            t for t in data.get("tables", [])
            if (t.get("clause", "").split(".")[0].upper() == ch)
        ]
        ch_meta = data.get("chapter_page_map", {}).get(ch if ch != "A" else "FL", {})
        if clauses or tables:
            out_stds.append({
                "meta": meta,
                "ch_meta": ch_meta,
                "clauses": clauses,
                "tables": tables,
            })

    if as_json:
        print(json.dumps({
            "chapter": ch,
            "std_filter": std_ids,
            "results": [
                {
                    "standard_id": e["meta"]["id"],
                    "standard_label": e["meta"]["label"],
                    "chapter_page_map": e["ch_meta"],
                    "clause_count": len(e["clauses"]),
                    "table_count": len(e["tables"]),
                    "tables": e["tables"],
                    "clauses": e["clauses"][:limit],
                }
                for e in out_stds
            ],
        }, ensure_ascii=False, indent=2))
        return 0 if out_stds else 1

    if not out_stds:
        print(f"未找到第 `{chapter}` 章记录（18J811-1: 1~12,A~D；GB 50352: 1~8；GB 55038: 1~7；09J801: 0~9）。")
        return 1

    for e in out_stds:
        meta = e["meta"]
        clauses = e["clauses"]
        tables = e["tables"]
        ch_meta = e["ch_meta"]
        title = clauses[0]["chapter_title"] if clauses else ch_meta.get("title", "")
        print(f"# [{meta['id']}] 第 {ch} 章：{title}（{meta['label']}）")
        if ch_meta:
            sub_rng = ch_meta.get("atlas_range") or ch_meta.get("std_range") or ""
            print(f"- **整章 PDF 页码**：p.{ch_meta.get('pdf_start')}-{ch_meta.get('pdf_end')}（{meta['page_sub_label']} `{sub_rng}`）")
        print(f"- **索引条目数**：{len(clauses)} | **直抽参数表数**：{len(tables)}\n")
        if tables:
            print("## 本章参数表")
            for t in tables:
                print(f"- `{meta['table_rel_dir']}/{t['filename']}` | §{t.get('clause')} | {format_pages(meta, t)} | {t['title']}")
            print()
        print(f"## 条款/图种目录（前 {min(len(clauses), limit)} / {len(clauses)} 条）")
        for c in clauses[:limit]:
            flag = " [全文强制]" if c.get("mandatory") else (" [需复核现行通规]" if c.get("superseded_check") else "")
            if c.get("overrides_gb50352"):
                flag += " [升级/覆写GB50352]"
            snippet = (c.get("key_points") or c["text"])[:110].replace("\n", " ")
            print(f"- **§{c['clause']}**（{format_pages(meta, c)}）{flag}：{snippet}")
        print()
    return 0


def cmd_keyword(std_ids: List[str], keyword_parts: List[str], limit: int, as_json: bool) -> int:
    tokens = tokenize(keyword_parts)
    keyword_str = " ".join(keyword_parts)
    per_std_results = []
    total_clauses = 0
    total_tables = 0

    for sid in std_ids:
        meta, data = load_std(sid)
        clause_hits = []
        for c in data.get("clauses", []):
            hay = " ".join([
                c.get("clause", ""),
                c.get("chapter_title", ""),
                c.get("section_title", ""),
                c.get("bookmark_title", ""),
                c.get("key_points", ""),
                c.get("text", ""),
                c.get("superseded_note", ""),
                c.get("override_note", ""),
            ]).lower()
            if all(tok in hay for tok in tokens):
                score = sum(hay.count(tok) for tok in tokens)
                sec_hay = f"{c.get('section_title', '')} {c.get('chapter_title', '')} {c.get('bookmark_title', '')}".lower()
                score += sum(4 for tok in tokens if tok in sec_hay)
                if c.get("mandatory"):
                    score += 2
                if c.get("overrides_gb50352"):
                    score += 2
                if c.get("superseded_check"):
                    score += 1
                clause_hits.append((score, c))
        clause_hits.sort(key=lambda x: (-x[0], x[1]["pdf_pages"][0] if x[1].get("pdf_pages") else 999))

        table_hits = []
        for t in data.get("tables", []):
            body = read_table_text(meta, t["filename"])
            hay = f"{t.get('title', '')} {t.get('filename', '')} {body}".lower()
            if all(tok in hay for tok in tokens):
                table_hits.append(t)

        bm_hits = []
        for bm in data.get("bookmarks", []):
            title_l = bm.get("title", "").lower()
            if all(tok in title_l for tok in tokens):
                bm_hits.append(bm)

        if clause_hits or table_hits or bm_hits:
            total_clauses += len(clause_hits)
            total_tables += len(table_hits)
            per_std_results.append({
                "meta": meta,
                "clause_hits": clause_hits,
                "table_hits": table_hits,
                "bm_hits": bm_hits,
            })

    if as_json:
        print(json.dumps({
            "keyword": keyword_str,
            "tokens": tokens,
            "std_filter": std_ids,
            "total_matched_clauses": total_clauses,
            "total_matched_tables": total_tables,
            "results": [
                {
                    "standard_id": r["meta"]["id"],
                    "standard_label": r["meta"]["label"],
                    "matched_clauses": len(r["clause_hits"]),
                    "matched_tables": len(r["table_hits"]),
                    "matched_bookmarks": len(r["bm_hits"]),
                    "bookmarks": r["bm_hits"][:limit],
                    "tables": r["table_hits"][:limit],
                    "clauses": [c for _, c in r["clause_hits"][:limit]],
                }
                for r in per_std_results
            ],
        }, ensure_ascii=False, indent=2))
        return 0 if (total_clauses or total_tables or any(r["bm_hits"] for r in per_std_results)) else 1

    if not per_std_results:
        print(f"未命中关键词 `{keyword_str}`（范围：{', '.join(std_ids)}）。请尝试精简关键词（如 `门 开启`、`层高`、`电梯`、`平面图 标注`、`门窗表`）。")
        return 1

    print(f"跨规范关键词 `{keyword_str}` 命中：共 {total_clauses} 条条款/深度条目，{total_tables} 张参数表\n")
    for r in per_std_results:
        meta = r["meta"]
        clause_hits = r["clause_hits"]
        table_hits = r["table_hits"]
        bm_hits = r["bm_hits"]
        bm_info = f" / {len(bm_hits)} 条电子书签" if bm_hits else ""
        print(f"## [{meta['id']}] {meta['label']}（命中 {len(clause_hits)} 条 / {len(table_hits)} 张表{bm_info}）")
        if bm_hits:
            print("### 命中电子书签（精确样图页码）")
            for bm in bm_hits[:8]:
                print(f"- `09J801 p.{bm['page']}` | {bm['title'].strip()}")
            print()
        if table_hits:
            print("### 命中参数/深度表")
            for t in table_hits[:6]:
                print(f"- `{meta['table_rel_dir']}/{t['filename']}` | §{t.get('clause') or '-'} | {format_pages(meta, t)} | {t['title']}")
            print()
        if clause_hits:
            show_n = min(len(clause_hits), limit)
            print(f"### 命中条款/深度说明（展示前 {show_n} / {len(clause_hits)} 条）")
            for _, c in clause_hits[:show_n]:
                flags = []
                if c.get("mandatory"):
                    flags.append("**[全文强制]**")
                if c.get("overrides_gb50352"):
                    flags.append("**[升级/覆写GB50352]**")
                if c.get("superseded_check"):
                    flags.append("**[需复核现行通规]**")
                flag = (" " + " ".join(flags)) if flags else ""
                sec_str = f" · {c['section_title']}" if c.get("section_title") else ""
                print(f"- **§{c['clause']}**（{format_pages(meta, c)}{sec_str}）{flag}")
                body_src = c.get("key_points") if meta["id"] == "09j801" and c.get("key_points") else c["text"]
                snippet = body_src.replace("\n", " ")[:260]
                print(f"  {snippet}")
                if c.get("tables"):
                    print(f"  关联表：{', '.join(meta['table_rel_dir'] + '/' + fn for fn in c['tables'])}")
                if c.get("override_note"):
                    print(f"  新规覆写：{c['override_note']}")
                if c.get("superseded_check"):
                    print(f"  复核提示：{c['superseded_note']}")
        print()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="统一天正建筑规范制图 0-Token 跨 4 规范条款与参数表查询工具（18J811-1 + GB 50352-2019 + GB 55038-2025 + 09J801）"
    )
    parser.add_argument(
        "--std",
        choices=["all", "18j811", "gb50352", "gb55038", "residential", "09j801", "depth"],
        default="all",
        help="规范范围：all（默认，4本联查）、18j811、gb50352、gb55038（别名 residential）、09j801（别名 depth）",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--clause", help="按条款/条目号查询，如 4.1.2、4.2.4、6.11.9、5.5.17、4.3.4")
    group.add_argument("--canonical", help="按 规范编号@版本#条款(款号) 精确查询")
    group.add_argument("--rule", help="按规则号查询规则卡及溯源")
    group.add_argument("--keyword", nargs="+", help="按关键词跨规范检索（支持空格多词 AND，如 --keyword 平面图 标注）")
    group.add_argument("--chapter", help="按章号列出本章条款与参数表，如 4、5、6、7、A")
    group.add_argument("--table", nargs="+", help="按表号或关键词输出完整 Markdown 参数表")
    group.add_argument("--list-tables", action="store_true", help="列出全部直抽参数与深度表清单")
    parser.add_argument("--with-table", action="store_true", help="配合 --clause 强制输出关联表全文")
    parser.add_argument("--limit", type=int, default=12, help="每本规范最多输出条数（默认 12）")
    parser.add_argument("--json", action="store_true", help="输出标准 JSON 格式")
    args = parser.parse_args()

    std_ids = selected_std_ids(args.std)
    if args.canonical:
        return cmd_canonical(std_ids, args.canonical, args.json, args.with_table)
    if args.rule:
        return cmd_rule(args.rule, args.json)
    if args.list_tables:
        return cmd_list_tables(std_ids, args.json)
    if args.clause:
        return cmd_clause(std_ids, args.clause, args.json, args.with_table)
    if args.table:
        return cmd_table(std_ids, args.table, args.json)
    if args.chapter:
        return cmd_chapter(std_ids, args.chapter, args.limit, args.json)
    if args.keyword:
        return cmd_keyword(std_ids, args.keyword, args.limit, args.json)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.exit(0)
