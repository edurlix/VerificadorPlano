"""Comparador de planos DXF (Plano A vs. Plano B o captura de referencia).

Compara cantidades de salidas, accesorios, metrajes de tubería/cableado y cargas eléctricas,
clasificando variaciones como: Aumentó, Disminuyó, Sin cambio, Nuevo o Eliminado.
"""

from __future__ import annotations

from typing import Any


def _diff_status(val_a: float, val_b: float, tol: float = 1e-6) -> str:
    if abs(val_a) <= tol and val_b > tol:
        return "Nuevo"
    if val_a > tol and abs(val_b) <= tol:
        return "Eliminado"
    delta = val_b - val_a
    if delta > tol:
        return "Aumentó"
    if delta < -tol:
        return "Disminuyó"
    return "Sin cambio"


def _pct_change(val_a: float, val_b: float) -> float | None:
    if abs(val_a) <= 1e-9:
        return None if abs(val_b) <= 1e-9 else 100.0
    return round(((val_b - val_a) / val_a) * 100.0, 1)


def compare_plans(
    parse_a: dict[str, Any],
    study_a: dict[str, Any],
    parse_b: dict[str, Any],
    study_b: dict[str, Any],
) -> dict[str, Any]:
    """Compara dos planos procesados (A = base/referencia, B = nuevo/revisado)."""
    plan_a_name = parse_a.get("plan_name", "Plano A")
    plan_b_name = parse_b.get("plan_name", "Plano B")

    # 1. Comparación de Salidas
    map_out_a = {o["outlet_id"]: o for o in parse_a.get("outlets", [])}
    map_out_b = {o["outlet_id"]: o for o in parse_b.get("outlets", [])}
    all_out_ids = sorted(set(map_out_a) | set(map_out_b))

    outlets_diff: list[dict[str, Any]] = []
    for oid in all_out_ids:
        oa = map_out_a.get(oid, {})
        ob = map_out_b.get(oid, {})
        cnt_a = int(oa.get("count", 0))
        cnt_b = int(ob.get("count", 0))
        delta = cnt_b - cnt_a
        outlets_diff.append(
            {
                "outlet_id": oid,
                "name": ob.get("name") or oa.get("name", oid),
                "category": ob.get("category") or oa.get("category", "General"),
                "count_a": cnt_a,
                "count_b": cnt_b,
                "delta": delta,
                "delta_pct": _pct_change(cnt_a, cnt_b),
                "status": _diff_status(cnt_a, cnt_b),
            }
        )
    outlets_diff.sort(key=lambda r: (-abs(r["delta"]), r["name"]))

    # 2. Comparación de Accesorios
    map_acc_a = {(a["accessory"], a["unit"]): a for a in parse_a.get("accessories", [])}
    map_acc_b = {(a["accessory"], a["unit"]): a for a in parse_b.get("accessories", [])}
    all_acc_keys = sorted(set(map_acc_a) | set(map_acc_b))

    accessories_diff: list[dict[str, Any]] = []
    for key in all_acc_keys:
        qa = float(map_acc_a.get(key, {}).get("quantity", 0.0))
        qb = float(map_acc_b.get(key, {}).get("quantity", 0.0))
        delta = round(qb - qa, 2)
        accessories_diff.append(
            {
                "accessory": key[0],
                "unit": key[1],
                "qty_a": round(qa, 2),
                "qty_b": round(qb, 2),
                "delta": delta,
                "delta_pct": _pct_change(qa, qb),
                "status": _diff_status(qa, qb, tol=1e-3),
            }
        )
    accessories_diff.sort(key=lambda r: (-abs(r["delta"]), r["accessory"]))

    # 3. Comparación de Tuberías (agregado por conduit_id para soportar cambios de nombres de capa)
    def _agg_conduits(conduits: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        agg: dict[str, dict[str, Any]] = {}
        for c in conduits:
            cid = c["conduit_id"]
            if cid not in agg:
                agg[cid] = {
                    "conduit_id": cid,
                    "conduit_name": c["conduit_name"],
                    "material": c["material"],
                    "diameter": c["diameter"],
                    "raw_length_m": 0.0,
                    "length_with_waste_m": 0.0,
                    "total_wire_m": 0.0,
                }
            agg[cid]["raw_length_m"] += float(c["raw_length_m"])
            agg[cid]["length_with_waste_m"] += float(c["length_with_waste_m"])
            agg[cid]["total_wire_m"] += float(c["total_wire_m"])
        return agg

    cond_a = _agg_conduits(parse_a.get("conduits", []))
    cond_b = _agg_conduits(parse_b.get("conduits", []))
    all_cond_ids = sorted(set(cond_a) | set(cond_b))

    conduits_diff: list[dict[str, Any]] = []
    for cid in all_cond_ids:
        ca = cond_a.get(cid, {})
        cb = cond_b.get(cid, {})
        raw_a = round(float(ca.get("raw_length_m", 0.0)), 2)
        raw_b = round(float(cb.get("raw_length_m", 0.0)), 2)
        waste_a = round(float(ca.get("length_with_waste_m", 0.0)), 2)
        waste_b = round(float(cb.get("length_with_waste_m", 0.0)), 2)
        wire_a = round(float(ca.get("total_wire_m", 0.0)), 2)
        wire_b = round(float(cb.get("total_wire_m", 0.0)), 2)

        conduits_diff.append(
            {
                "conduit_id": cid,
                "conduit_name": cb.get("conduit_name") or ca.get("conduit_name", cid),
                "material": cb.get("material") or ca.get("material", "-"),
                "diameter": cb.get("diameter") or ca.get("diameter", "-"),
                "raw_m_a": raw_a,
                "raw_m_b": raw_b,
                "delta_raw_m": round(raw_b - raw_a, 2),
                "with_waste_m_a": waste_a,
                "with_waste_m_b": waste_b,
                "delta_with_waste_m": round(waste_b - waste_a, 2),
                "wire_m_a": wire_a,
                "wire_m_b": wire_b,
                "delta_wire_m": round(wire_b - wire_a, 2),
                "delta_pct": _pct_change(raw_a, raw_b),
                "status": _diff_status(raw_a, raw_b, tol=1e-2),
            }
        )
    conduits_diff.sort(key=lambda r: (-abs(r["delta_with_waste_m"]), r["material"]))

    # 4. Comparación de Cableado por Salida
    w_a = {w["outlet_id"]: w for w in parse_a.get("wiring_by_outlet", [])}
    w_b = {w["outlet_id"]: w for w in parse_b.get("wiring_by_outlet", [])}
    all_w_ids = sorted(set(w_a) | set(w_b))
    wiring_diff: list[dict[str, Any]] = []
    for oid in all_w_ids:
        wa = w_a.get(oid, {})
        wb = w_b.get(oid, {})
        tot_a = round(float(wa.get("total_wire_m", 0.0)), 2)
        tot_b = round(float(wb.get("total_wire_m", 0.0)), 2)
        wiring_diff.append(
            {
                "outlet_id": oid,
                "outlet_name": wb.get("outlet_name") or wa.get("outlet_name", oid),
                "wire_m_a": tot_a,
                "wire_m_b": tot_b,
                "delta_wire_m": round(tot_b - tot_a, 2),
                "delta_pct": _pct_change(tot_a, tot_b),
                "status": _diff_status(tot_a, tot_b, tol=1e-2),
            }
        )

    # 5. Comparación de Cargas Eléctricas
    ps_a = study_a.get("panel_summary", {})
    ps_b = study_b.get("panel_summary", {})
    sum_a = parse_a.get("summary", {})
    sum_b = parse_b.get("summary", {})

    metric_specs = [
        ("Salidas totales", "und", sum_a.get("total_outlets", 0), sum_b.get("total_outlets", 0)),
        ("Tubería real total", "m", sum_a.get("total_conduit_raw_m", 0.0), sum_b.get("total_conduit_raw_m", 0.0)),
        ("Tubería con desperdicio", "m", sum_a.get("total_conduit_with_waste_m", 0.0), sum_b.get("total_conduit_with_waste_m", 0.0)),
        ("Cableado total (c/ bajadas)", "m", sum_a.get("total_wire_with_drops_m", 0.0), sum_b.get("total_wire_with_drops_m", 0.0)),
        ("Potencia Instalada", "kW", ps_a.get("installed_kw", 0.0), ps_b.get("installed_kw", 0.0)),
        ("Potencia Aparente Instalada", "kVA", ps_a.get("installed_kva", 0.0), ps_b.get("installed_kva", 0.0)),
        ("Potencia Demandada", "kW", ps_a.get("demanded_kw", 0.0), ps_b.get("demanded_kw", 0.0)),
        ("Potencia Aparente Demandada", "kVA", ps_a.get("demanded_kva", 0.0), ps_b.get("demanded_kva", 0.0)),
        ("Corriente Total Tablero", "A", ps_a.get("total_current_a", 0.0), ps_b.get("total_current_a", 0.0)),
        ("Polos / Espacios Usados", "polos", ps_a.get("used_poles", 0), ps_b.get("used_poles", 0)),
        ("Tablero Recomendado", "espacios", ps_a.get("recommended_panel_spaces", 0), ps_b.get("recommended_panel_spaces", 0)),
        ("Caída de Tensión Máx. Ramal", "%", ps_a.get("max_branch_dv_pct", 0.0), ps_b.get("max_branch_dv_pct", 0.0)),
    ]

    electrical_diff: list[dict[str, Any]] = []
    for label, unit, va, vb in metric_specs:
        fa = round(float(va), 3)
        fb = round(float(vb), 3)
        delta = round(fb - fa, 3)
        electrical_diff.append(
            {
                "metric": label,
                "unit": unit,
                "plan_a": fa,
                "plan_b": fb,
                "delta": delta,
                "delta_pct": _pct_change(fa, fb),
                "status": _diff_status(fa, fb, tol=1e-3),
            }
        )

    return {
        "plan_a_name": plan_a_name,
        "plan_b_name": plan_b_name,
        "summary": {
            "delta_outlets": int(sum_b.get("total_outlets", 0)) - int(sum_a.get("total_outlets", 0)),
            "delta_conduit_m": round(
                float(sum_b.get("total_conduit_with_waste_m", 0.0))
                - float(sum_a.get("total_conduit_with_waste_m", 0.0)),
                2,
            ),
            "delta_wire_m": round(
                float(sum_b.get("total_wire_with_drops_m", 0.0))
                - float(sum_a.get("total_wire_with_drops_m", 0.0)),
                2,
            ),
            "delta_demanded_kva": round(
                float(ps_b.get("demanded_kva", 0.0)) - float(ps_a.get("demanded_kva", 0.0)),
                3,
            ),
            "delta_current_a": round(
                float(ps_b.get("total_current_a", 0.0)) - float(ps_a.get("total_current_a", 0.0)),
                2,
            ),
        },
        "outlets_diff": outlets_diff,
        "accessories_diff": accessories_diff,
        "conduits_diff": conduits_diff,
        "wiring_diff": wiring_diff,
        "electrical_diff": electrical_diff,
    }
