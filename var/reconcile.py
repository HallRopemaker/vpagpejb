#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reconcile Olymp deals vs 1C orders vs warehouse movements by GUID."""

import re
import json
from collections import defaultdict, OrderedDict

OLYMP = "/workspace/var/deal_reconciliation_olymp_export.md"
ONEC = "/workspace/var/deal_reconciliation_1c_export.md"

GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def split_row(line):
    # markdown table row -> list of cell strings (trimmed)
    line = line.strip()
    if not line.startswith("|"):
        return None
    parts = [c.strip() for c in line.strip().strip("|").split("|")]
    return parts


# ---------------------------------------------------------------------------
# Parse Olymp export
# ---------------------------------------------------------------------------
def parse_olymp(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    deals = OrderedDict()  # code -> {deal_id, deal_ref_key, deal_ref_key_erp, lines: [{erp, ref, name}]}
    # Parse summary table for deal_ref_key_erp etc.
    in_summary = False
    in_detail = False
    cur = None
    section = None  # which block inside a detail

    for i, line in enumerate(lines):
        if line.startswith("## Сводка по сделкам"):
            in_summary = True
            continue
        if line.startswith("## Детализация по сделкам"):
            in_summary = False
            in_detail = True
            continue

        if in_summary:
            parts = split_row(line)
            if not parts or len(parts) < 6:
                continue
            if parts[0] in ("Код заявки",) or set(parts[0]) <= set("-: "):
                continue
            code = parts[0]
            deals.setdefault(code, {
                "code": code,
                "deal_id": parts[1],
                "deal_ref_key": parts[2],
                "deal_ref_key_erp": parts[3],
                "summary_lines": parts[4],
                "summary_uniq_erp": parts[5],
                "lines": [],
            })
            continue

        if in_detail:
            if line.startswith("### "):
                code = line[4:].strip()
                cur = deals.setdefault(code, {
                    "code": code, "deal_id": "", "deal_ref_key": "",
                    "deal_ref_key_erp": "", "lines": [],
                })
                section = "meta"
                continue
            if cur is None:
                continue
            parts = split_row(line)
            if not parts:
                continue
            # header / separator detection
            if parts[0] == "nomenclature_ref_key_erp":
                section = "table"
                continue
            if set("".join(parts)) <= set("-: "):
                continue
            if section == "table" and len(parts) >= 3:
                erp = parts[0]
                ref = parts[1]
                name = parts[2]
                cur["lines"].append({"erp": erp, "ref": ref, "name": name})

    return deals


# ---------------------------------------------------------------------------
# Parse 1C export
# ---------------------------------------------------------------------------
def parse_1c(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    summary = OrderedDict()
    in_summary = False
    in_detail = False
    in_unbound = False
    cur = None
    block = None  # 'order' or 'moves'
    deals = OrderedDict()
    unbound = []

    for line in lines:
        if line.startswith("## Сводка: заказ по сделке"):
            in_summary = True
            continue
        if line.startswith("## Детализация по сделкам"):
            in_summary = False
            in_detail = True
            continue
        if line.startswith("## Движения без привязки"):
            in_detail = False
            in_unbound = True
            cur = None
            continue

        if in_summary:
            parts = split_row(line)
            if not parts or len(parts) < 8:
                continue
            if parts[0].startswith("Код заявки") or set("".join(parts)) <= set("-: "):
                continue
            code = parts[0]
            summary[code] = {
                "code": code,
                "deal_ref_key_erp": parts[1],
                "order_found": parts[2],
                "number_1c": parts[3],
                "order_ref": parts[4],
                "how_found": parts[5],
                "order_lines_n": parts[6],
                "move_lines_n": parts[7],
            }
            continue

        if in_detail:
            if line.startswith("### "):
                code = line[4:].strip()
                cur = deals.setdefault(code, {
                    "code": code,
                    "order_found": False,
                    "order_ref": "",
                    "number_1c": "",
                    "how_found": "",
                    "ref_matches": "",
                    "order_items": [],   # raw rows {key,name,qty}
                    "moves": [],         # raw rows {doc,date,key,name,qty,naznach}
                })
                block = "meta"
                continue
            if cur is None:
                continue
            if line.startswith("- **Заказ 1С: не найден**"):
                cur["order_found"] = False
                continue
            m = re.match(r"- Заказ Ref_Key: `([^`]*)`", line)
            if m:
                cur["order_found"] = True
                cur["order_ref"] = m.group(1)
                continue
            m = re.match(r"- Заказ Number: `([^`]*)`", line)
            if m:
                cur["number_1c"] = m.group(1)
                continue
            m = re.match(r"- Как найден: `([^`]*)`", line)
            if m:
                cur["how_found"] = m.group(1)
                continue
            m = re.match(r"- ref совпадает с Olymp: `([^`]*)`", line)
            if m:
                cur["ref_matches"] = m.group(1)
                continue
            if line.startswith("#### Товары заказа"):
                block = "order"
                continue
            if line.startswith("#### Движения на склад"):
                block = "moves"
                continue
            parts = split_row(line)
            if not parts:
                continue
            if parts[0] in ("Номенклатура_Key", "Документ"):
                continue
            if set("".join(parts)) <= set("-: "):
                continue
            if block == "order" and len(parts) >= 3:
                cur["order_items"].append({
                    "key": parts[0], "name": parts[1], "qty": parts[2]})
            elif block == "moves" and len(parts) >= 6:
                cur["moves"].append({
                    "doc": parts[0], "date": parts[1], "key": parts[2],
                    "name": parts[3], "qty": parts[4], "naznach": parts[5]})
            continue

        if in_unbound:
            parts = split_row(line)
            if not parts or len(parts) < 6:
                continue
            if parts[0] == "Документ" or set("".join(parts)) <= set("-: "):
                continue
            unbound.append({
                "doc": parts[0], "date": parts[1], "key": parts[2],
                "name": parts[3], "qty": parts[4], "naznach": parts[5]})

    return summary, deals, unbound


def to_float(s):
    s = (s or "").strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


# Known "same product, different card" GUID pairs (Olymp guid -> order guid)
# These are NOT typos: they are distinct catalog cards, so the autofact would
# NOT match them. Flagged as real GUID mismatches but annotated as known pairs.
KNOWN_PAIRS = {
    # Ортез-1: Olymp card vs order card
    ("402b95da-3bba-11f0-8bbb-503eaa0f5bf0", "bfa47aad-d26e-11f0-8bd5-b42e991a1961"): "Ортез-1: две карточки одного продукта",
}


def reconcile(olymp, summary, onec):
    deals = []
    for code in olymp:
        o = olymp[code]
        s = summary[code]
        c = onec[code]

        # Olymp GUIDs (erp) and count of lines without erp
        olymp_guids = set()
        olymp_no_erp = 0
        for ln in o["lines"]:
            if ln["erp"]:
                olymp_guids.add(ln["erp"])
            else:
                olymp_no_erp += 1

        # Order aggregation by GUID
        order_qty = defaultdict(float)
        order_name = {}
        for it in c["order_items"]:
            order_qty[it["key"]] += to_float(it["qty"])
            order_name.setdefault(it["key"], it["name"])
        order_guids = set(order_qty)

        # Movement aggregation by GUID
        move_qty = defaultdict(float)
        move_docs = defaultdict(set)
        move_name = {}
        for mv in c["moves"]:
            move_qty[mv["key"]] += to_float(mv["qty"])
            move_docs[mv["key"]].add(mv["doc"])
            move_name.setdefault(mv["key"], mv["name"])
        move_guids = set(move_qty)

        order_found = c["order_found"]
        ref_matches = (c["ref_matches"] == "True")
        how = c["how_found"]
        reliable = order_found and ref_matches

        # build union of guids
        union = olymp_guids | order_guids | move_guids
        guid_rows = []
        for g in sorted(union):
            guid_rows.append({
                "guid": g,
                "in_olymp": g in olymp_guids,
                "in_order": g in order_guids,
                "order_qty": order_qty.get(g),
                "in_move": g in move_guids,
                "move_qty": move_qty.get(g),
                "move_docs": sorted(move_docs.get(g, [])),
                "name": order_name.get(g) or move_name.get(g) or "",
            })

        deals.append({
            "code": code,
            "deal_ref_key_erp": o["deal_ref_key_erp"],
            "order_found": order_found,
            "ref_matches": ref_matches,
            "reliable": reliable,
            "how_found": how,
            "number_1c": c["number_1c"],
            "order_ref": c["order_ref"],
            "olymp_guids": sorted(olymp_guids),
            "olymp_no_erp": olymp_no_erp,
            "olymp_line_count": len(o["lines"]),
            "order_guids": sorted(order_guids),
            "move_guids": sorted(move_guids),
            "guid_rows": guid_rows,
        })
    return deals


def classify(d):
    """Return list of (category, guid, detail) issues and an overall status."""
    issues = []
    code = d["code"]

    if not d["order_found"]:
        # distinguish: had ref but 404, vs no ref at all
        if d["deal_ref_key_erp"]:
            issues.append(("ORDER_NOT_FOUND_REF404", "",
                           "deal_ref_key_erp есть, но заказа в 1С нет"))
        else:
            issues.append(("ORDER_NOT_FOUND_NOREF", "",
                           "нет deal_ref_key_erp и заказ не найден"))
        # still report unmappable olymp lines
        if d["olymp_no_erp"]:
            issues.append(("NO_ERP_IN_CSV", "",
                           f"{d['olymp_no_erp']} строк Olymp без nomenclature_ref_key_erp"))
        return issues

    if not d["ref_matches"]:
        issues.append(("ORDER_FOUND_NOT_BY_REF", "",
                       f"заказ {d['number_1c']} найден как {d['how_found']}, ref не совпал с Olymp"))

    if d["olymp_no_erp"]:
        issues.append(("NO_ERP_IN_CSV", "",
                       f"{d['olymp_no_erp']} строк Olymp без GUID (нельзя сопоставить)"))

    for r in d["guid_rows"]:
        g = r["guid"]
        o = r["in_olymp"]
        inord = r["in_order"]
        inmv = r["in_move"]
        oq = r["order_qty"]
        mq = r["move_qty"]

        if o and not inord:
            issues.append(("OLYMP_NOT_IN_ORDER", g, "GUID в Olymp, нет в заказе"))
        if inord and not o:
            # extra in order vs olymp; but if olymp has GUIDs at all
            if d["olymp_guids"]:
                issues.append(("ORDER_NOT_IN_OLYMP", g, "GUID в заказе, нет в Olymp"))
            else:
                issues.append(("ORDER_NOT_IN_OLYMP_NOCSVGUID",
                               g, "GUID в заказе; в Olymp нет ни одного GUID для сверки"))
        if inmv and not inord:
            issues.append(("MOVE_NOT_IN_ORDER", g,
                           f"на склад пришло (qty {mq}), нет в заказе"))
        if inmv and not o:
            issues.append(("MOVE_NOT_IN_OLYMP", g,
                           f"на склад пришло (qty {mq}), нет в Olymp"))
        if inmv and inord:
            if mq > oq + 1e-9:
                issues.append(("QTY_MOVE_GT_ORDER", g,
                               f"склад {mq} > заказ {oq}"))
            elif mq < oq - 1e-9:
                issues.append(("QTY_MOVE_LT_ORDER", g,
                               f"склад {mq} < заказ {oq} (частично)"))
        if inord and not inmv:
            issues.append(("ORDER_NOT_SHIPPED", g,
                           f"в заказе {oq}, на склад не пришло"))

    return issues


if __name__ == "__main__":
    olymp = parse_olymp(OLYMP)
    summary, onec, unbound = parse_1c(ONEC)

    print("Olymp deals parsed:", len(olymp))
    print("Olymp total tmc lines:", sum(len(d["lines"]) for d in olymp.values()))
    print("1C summary rows:", len(summary))
    print("1C detail deals:", len(onec))
    print("Unbound movement rows:", len(unbound))
    oc, sc, dc = set(olymp), set(summary), set(onec)
    print("codes olymp-summary diff:", oc ^ sc)
    print("codes summary-detail diff:", sc ^ dc)
    print("=" * 70)

    deals = reconcile(olymp, summary, onec)

    cat_counts = defaultdict(int)
    cat_deals = defaultdict(set)
    deal_issues = {}
    for d in deals:
        iss = classify(d)
        deal_issues[d["code"]] = iss
        for cat, g, det in iss:
            cat_counts[cat] += 1
            cat_deals[cat].add(d["code"])

    print("ISSUE CATEGORY COUNTS (occurrences / distinct deals):")
    for cat in sorted(cat_counts, key=lambda k: -cat_counts[k]):
        print(f"  {cat:32s} {cat_counts[cat]:4d} occ  {len(cat_deals[cat]):3d} deals")

    # ---- per-deal status -------------------------------------------------
    # Categories that make GUID comparison "broken"
    HARD = {"OLYMP_NOT_IN_ORDER", "ORDER_NOT_IN_OLYMP",
            "ORDER_NOT_IN_OLYMP_NOCSVGUID", "MOVE_NOT_IN_ORDER",
            "MOVE_NOT_IN_OLYMP", "QTY_MOVE_GT_ORDER"}
    SOFT = {"ORDER_NOT_SHIPPED", "QTY_MOVE_LT_ORDER", "NO_ERP_IN_CSV"}

    status = {}
    for d in deals:
        code = d["code"]
        iss = deal_issues[code]
        cats = {c for c, g, det in iss}
        if not d["order_found"]:
            status[code] = "NOT_FOUND"
        elif not d["ref_matches"]:
            status[code] = "NOT_BY_REF"
        elif cats & HARD:
            status[code] = "MISMATCH"
        else:
            status[code] = "OK"

    by_status = defaultdict(list)
    for d in deals:
        by_status[status[d["code"]]].append(d["code"])

    print("=" * 70)
    print("PER-DEAL STATUS:")
    for st in ("OK", "MISMATCH", "NOT_BY_REF", "NOT_FOUND"):
        print(f"  {st:12s} {len(by_status[st]):3d}")
    print("  total", sum(len(v) for v in by_status.values()))

    # OK deals: distinguish shipped-complete / not-yet-shipped / partial
    print("=" * 70)
    print("OK DEALS DETAIL:")
    for code in by_status["OK"]:
        d = next(x for x in deals if x["code"] == code)
        cats = {c for c, g, det in deal_issues[code]}
        tag = []
        if "ORDER_NOT_SHIPPED" in cats:
            tag.append("не отгружали")
        if "QTY_MOVE_LT_ORDER" in cats:
            tag.append("частичная отгрузка")
        if d["move_guids"]:
            tag.append("есть движения")
        if "NO_ERP_IN_CSV" in cats:
            tag.append("есть Olymp-строки без GUID")
        print(f"  {code:18s} how={d['how_found']:18s} {', '.join(tag) if tag else 'склад=заказ'}")

    print("=" * 70)
    print("NOT_BY_REF DEALS:")
    for code in by_status["NOT_BY_REF"]:
        d = next(x for x in deals if x["code"] == code)
        print(f"  {code:18s} number={d['number_1c']:14s} how={d['how_found']:20s} ref={d['order_ref']}")

    # Save full structured output
    out = {
        "deals": deals,
        "deal_issues": {k: v for k, v in deal_issues.items()},
        "status": status,
        "by_status": {k: v for k, v in by_status.items()},
        "unbound_count": len(unbound),
    }
    with open("/workspace/var/reconcile_out.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("=" * 70)
    print("wrote reconcile_out.json")

    # ---- detailed per-deal dump for validation --------------------------
    with open("/workspace/var/reconcile_detail.txt", "w", encoding="utf-8") as f:
        for d in deals:
            code = d["code"]
            f.write(f"\n### {code}  [{status[code]}]  how={d['how_found']} "
                    f"ref_match={d['ref_matches']} number={d['number_1c']}\n")
            f.write(f"    deal_ref_key_erp={d['deal_ref_key_erp']}\n")
            f.write(f"    olymp_lines={d['olymp_line_count']} no_erp={d['olymp_no_erp']}\n")
            for r in d["guid_rows"]:
                flags = []
                flags.append("O" if r["in_olymp"] else "-")
                flags.append("Z" if r["in_order"] else "-")
                flags.append("M" if r["in_move"] else "-")
                f.write(f"      [{''.join(flags)}] {r['guid']} "
                        f"oq={r['order_qty']} mq={r['move_qty']} "
                        f"docs={','.join(r['move_docs'])[:40]} | {r['name'][:50]}\n")
            for cat, g, det in deal_issues[code]:
                f.write(f"      ! {cat} {g} :: {det}\n")
    print("wrote reconcile_detail.txt")
