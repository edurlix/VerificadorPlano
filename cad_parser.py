"""Módulo de lectura e inspección de planos AutoCAD DXF con `ezdxf`.

Funciones principales:
- Detección y conversión de unidades (`$INSUNITS` + escala manual).
- Inspección de capas, bloques (`INSERT`), atributos (`ATTRIB`) y textos (`TEXT`/`MTEXT`).
- Detección y conteo flexible de salidas eléctricas según reglas del catálogo.
- Cálculo de longitudes reales de tuberías (`LINE`, `LWPOLYLINE`, `POLYLINE`, `ARC`, `SPLINE`)
  y estimación de cableado con desperdicio/holgura y bajadas/subidas.
"""

from __future__ import annotations

import fnmatch
import math
import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf import path as ezpath
from ezdxf import recover

INSUNITS_MAP: dict[int, tuple[str, float]] = {
    0: ("Sin unidad ($INSUNITS=0)", 1.0),
    1: ("Pulgadas (in)", 0.0254),
    2: ("Pies (ft)", 0.3048),
    3: ("Millas (mi)", 1609.344),
    4: ("Milímetros (mm)", 0.001),
    5: ("Centímetros (cm)", 0.01),
    6: ("Metros (m)", 1.0),
    7: ("Kilómetros (km)", 1000.0),
    14: ("Decímetros (dm)", 0.1),
}

GEOMETRY_TYPES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "CIRCLE", "ELLIPSE"}
CIRCUIT_TAG_REGEX = re.compile(r"\b(C(?:TO|IRC)?[-_\s]?\d{1,3}|P\d{1,2}[-_]C\d{1,2})\b", re.IGNORECASE)


def load_dxf_document(source: str | Path | bytes) -> tuple[ezdxf.document.Drawing, list[str]]:
    """Carga un documento DXF desde ruta o bytes usando `ezdxf` con fallback `recover`."""
    warnings: list[str] = []

    if isinstance(source, (str, Path)):
        path = Path(source)
        try:
            doc = ezdxf.readfile(str(path))
            return doc, warnings
        except Exception:
            doc, auditor = recover.readfile(str(path))
            if auditor.has_errors:
                warnings.append(f"DXF recuperado con {len(auditor.errors)} errores de auditoría.")
            return doc, warnings

    if isinstance(source, (bytes, bytearray)):
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as tmp:
                tmp.write(source)
                tmp_path = tmp.name
            try:
                doc = ezdxf.readfile(tmp_path)
                return doc, warnings
            except Exception:
                doc, auditor = recover.readfile(tmp_path)
                if auditor.has_errors:
                    warnings.append(f"DXF recuperado con {len(auditor.errors)} errores de auditoría.")
                return doc, warnings
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    raise TypeError("Fuente DXF no soportada. Use ruta de archivo o bytes.")


def get_insunits_info(doc: ezdxf.document.Drawing) -> dict[str, Any]:
    """Obtiene la información de `$INSUNITS` del encabezado DXF."""
    code = int(doc.header.get("$INSUNITS", 0))
    label, factor = INSUNITS_MAP.get(code, (f"Código desconocido ({code})", 1.0))
    return {
        "insunits_code": code,
        "insunits_label": label,
        "base_factor_to_m": factor,
    }


def _match_any_pattern(value: str, patterns: list[str]) -> tuple[bool, int]:
    """Verifica coincidencia con patrones wildcard (`*`, `?`) o coincidencia exacta.

    Retorna `(matched, score)` donde score mayor indica coincidencia más específica.
    """
    if not value or not patterns:
        return False, 0
    val_u = value.strip().upper()
    best_score = 0
    for raw_pat in patterns:
        pat = raw_pat.strip().upper()
        if not pat:
            continue
        if val_u == pat:
            best_score = max(best_score, 4)
        elif "*" in pat or "?" in pat:
            if fnmatch.fnmatchcase(val_u, pat):
                best_score = max(best_score, 3)
        elif pat in val_u:
            best_score = max(best_score, 2)
    return best_score > 0, best_score


def _extract_insert_name(entity: Any) -> str:
    """Extrae el nombre del bloque (incluyendo soporte básico de bloques dinámicos)."""
    name = str(getattr(entity.dxf, "name", "") or "")
    # Algunos bloques dinámicos en AutoCAD empiezan con *U y guardan nombre efectivo en XDATA o propiedad
    if name.startswith("*U") and hasattr(entity, "has_xdata"):
        try:
            if entity.has_xdata("AcDbBlockRepBTag"):
                xdata = entity.get_xdata("AcDbBlockRepBTag")
                for code, val in xdata:
                    if code == 1000 and isinstance(val, str) and not val.startswith("*"):
                        return val
        except Exception:
            pass
    return name


def _extract_insert_attribs(entity: Any) -> dict[str, str]:
    """Extrae pares TAG=VALOR de los atributos (`ATTRIB`) de un `INSERT`."""
    attrs: dict[str, str] = {}
    if not hasattr(entity, "attribs"):
        return attrs
    try:
        for attrib in entity.attribs:
            tag = str(getattr(attrib.dxf, "tag", "") or "").strip()
            text = str(getattr(attrib.dxf, "text", "") or "").strip()
            if tag or text:
                attrs[tag or f"ATTR_{len(attrs)+1}"] = text
    except Exception:
        pass
    return attrs


def _extract_text_value(entity: Any) -> str:
    """Obtiene texto limpio de entidades `TEXT` o `MTEXT`."""
    etype = entity.dxftype()
    if etype == "TEXT":
        return str(getattr(entity.dxf, "text", "") or "").strip()
    if etype == "MTEXT":
        try:
            return str(entity.plain_text() or "").strip()
        except Exception:
            return str(getattr(entity, "text", "") or "").strip()
    return ""


def _entity_position_xy(entity: Any) -> tuple[float, float] | None:
    """Obtiene la coordenada XY representativa de un `INSERT`, `TEXT` o `MTEXT`."""
    try:
        ins = getattr(entity.dxf, "insert", None)
        if ins is not None:
            return float(ins[0]), float(ins[1])
    except Exception:
        pass
    return None


def compute_entity_length_raw(entity: Any) -> float:
    """Calcula la longitud geométrica exacta en unidades del dibujo DXF."""
    etype = entity.dxftype()

    if etype == "LINE":
        start = entity.dxf.start
        end = entity.dxf.end
        return math.dist((start[0], start[1], start[2]), (end[0], end[1], end[2]))

    if etype == "ARC":
        radius = float(entity.dxf.radius)
        start_ang = float(entity.dxf.start_angle)
        end_ang = float(entity.dxf.end_angle)
        delta_deg = (end_ang - start_ang) % 360.0
        if math.isclose(delta_deg, 0.0, abs_tol=1e-9):
            delta_deg = 360.0
        return abs(radius * math.radians(delta_deg))

    if etype == "CIRCLE":
        return abs(2.0 * math.pi * float(entity.dxf.radius))

    if etype in ("LWPOLYLINE", "POLYLINE"):
        total = 0.0
        try:
            for sub in entity.virtual_entities():
                total += compute_entity_length_raw(sub)
            return total
        except Exception:
            pass
        # Fallback vía path flattening
        try:
            p = ezpath.make_path(entity)
            pts = list(p.flattening(0.01))
            for i in range(1, len(pts)):
                total += math.dist(pts[i - 1], pts[i])
            return total
        except Exception:
            return 0.0

    if etype in ("SPLINE", "ELLIPSE"):
        try:
            p = ezpath.make_path(entity)
            pts = list(p.flattening(0.01))
            total = 0.0
            for i in range(1, len(pts)):
                total += math.dist(pts[i - 1], pts[i])
            return total
        except Exception:
            return 0.0

    return 0.0


def inspect_dxf(
    source: str | Path | bytes,
    *,
    unit_override_factor: float | None = None,
    manual_scale_factor: float = 1.0,
) -> dict[str, Any]:
    """Inspecciona un archivo DXF devolviendo capas, bloques, textos y resumen geométrico."""
    doc, warnings = load_dxf_document(source)
    msp = doc.modelspace()
    unit_info = get_insunits_info(doc)
    base_factor = unit_override_factor if unit_override_factor is not None else unit_info["base_factor_to_m"]
    effective_scale = float(base_factor) * float(manual_scale_factor)

    layer_stats: dict[str, dict[str, Any]] = {}
    for layer in doc.layers:
        lname = layer.dxf.name
        layer_stats[lname] = {
            "layer": lname,
            "color": int(getattr(layer.dxf, "color", 7)),
            "is_on": bool(layer.is_on()),
            "is_frozen": bool(layer.is_frozen()),
            "total_entities": 0,
            "insert_count": 0,
            "geometry_count": 0,
            "text_count": 0,
            "geometry_length_m": 0.0,
        }

    block_stats: dict[tuple[str, str], dict[str, Any]] = {}
    text_items: list[dict[str, Any]] = []
    entity_counts: dict[str, int] = defaultdict(int)

    for entity in msp:
        etype = entity.dxftype()
        entity_counts[etype] += 1
        layer_name = str(getattr(entity.dxf, "layer", "0") or "0")

        if layer_name not in layer_stats:
            layer_stats[layer_name] = {
                "layer": layer_name,
                "color": 7,
                "is_on": True,
                "is_frozen": False,
                "total_entities": 0,
                "insert_count": 0,
                "geometry_count": 0,
                "text_count": 0,
                "geometry_length_m": 0.0,
            }

        lstat = layer_stats[layer_name]
        lstat["total_entities"] += 1

        if etype == "INSERT":
            lstat["insert_count"] += 1
            bname = _extract_insert_name(entity)
            attrs = _extract_insert_attribs(entity)
            key = (bname, layer_name)
            if key not in block_stats:
                block_stats[key] = {
                    "block_name": bname,
                    "layer": layer_name,
                    "count": 0,
                    "sample_attribs": attrs,
                }
            block_stats[key]["count"] += 1
            if not block_stats[key]["sample_attribs"] and attrs:
                block_stats[key]["sample_attribs"] = attrs

        elif etype in GEOMETRY_TYPES:
            lstat["geometry_count"] += 1
            raw_len = compute_entity_length_raw(entity)
            lstat["geometry_length_m"] += raw_len * effective_scale

        elif etype in ("TEXT", "MTEXT"):
            lstat["text_count"] += 1
            txt = _extract_text_value(entity)
            pos = _entity_position_xy(entity)
            if txt:
                text_items.append({"text": txt, "layer": layer_name, "x": pos[0] if pos else None, "y": pos[1] if pos else None})

    return {
        "dxf_version": str(doc.dxfversion),
        "units": {
            **unit_info,
            "applied_base_factor_to_m": base_factor,
            "manual_scale_factor": manual_scale_factor,
            "effective_scale_to_m": effective_scale,
        },
        "warnings": warnings,
        "entity_counts": dict(sorted(entity_counts.items())),
        "layers": sorted(layer_stats.values(), key=lambda x: (-x["total_entities"], x["layer"])),
        "blocks": sorted(block_stats.values(), key=lambda x: (-x["count"], x["block_name"])),
        "texts_sample": text_items[:150],
        "total_texts": len(text_items),
    }


def _match_outlet_rule(
    outlet: dict[str, Any],
    *,
    block_name: str,
    layer_name: str,
    combined_text: str,
) -> tuple[bool, int, str]:
    """Evalúa si un elemento coincide con la regla de un tipo de salida.

    Retorna `(matched, score, source_label)`.
    """
    rules = outlet.get("detection_rules", {})
    block_pats = rules.get("block_names", [])
    layer_pats = rules.get("layers", [])
    text_pats = rules.get("text_patterns", [])
    mode = str(rules.get("match_mode", "any")).lower()

    m_block, s_block = _match_any_pattern(block_name, block_pats)
    m_layer, s_layer = _match_any_pattern(layer_name, layer_pats)
    m_text, s_text = _match_any_pattern(combined_text, text_pats)

    if mode == "block_only":
        return (m_block, s_block * 10, "bloque") if m_block else (False, 0, "")
    if mode == "layer_only":
        return (m_layer, s_layer * 3, "capa") if m_layer else (False, 0, "")
    if mode == "text_only":
        return (m_text, s_text * 5, "texto") if m_text else (False, 0, "")
    if mode == "all":
        checks = []
        score = 0
        if block_pats:
            checks.append(m_block)
            score += s_block * 10
        if layer_pats:
            checks.append(m_layer)
            score += s_layer * 3
        if text_pats:
            checks.append(m_text)
            score += s_text * 5
        return (bool(checks) and all(checks), score, "combinado")

    # Modo "any": prioriza bloque > texto > capa para evitar ambigüedades
    total_score = 0
    sources: list[str] = []
    if m_block:
        total_score += s_block * 10
        sources.append("bloque")
    if m_text:
        total_score += s_text * 5
        sources.append("texto")
    if m_layer:
        total_score += s_layer * 3
        sources.append("capa")

    if total_score > 0:
        return True, total_score, "+".join(sources)
    return False, 0, ""


def _extract_circuit_tag(texts: list[str]) -> str | None:
    """Busca una etiqueta de circuito tipo C1, C-02, CTO 3 dentro de textos/atributos."""
    for txt in texts:
        m = CIRCUIT_TAG_REGEX.search(txt)
        if m:
            return re.sub(r"\s+", "", m.group(1).upper())
    return None


def parse_dxf(
    source: str | Path | bytes,
    catalog: dict[str, Any],
    *,
    plan_name: str = "Plano",
    unit_override_factor: float | None = None,
    manual_scale_factor: float = 1.0,
    waste_pct_override: float | None = None,
    text_proximity_m: float = 1.8,
    detect_standalone_text: bool = False,
    manual_block_map: dict[str, str] | None = None,
    manual_layer_map: dict[str, str] | None = None,
    manual_conduit_layer_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Analiza un plano DXF completo aplicando las reglas del catálogo.

    Extrae:
    - Conteo de salidas detectadas e ítems no mapeados.
    - Explosión de accesorios por salida.
    - Metraje real de tuberías por tipo/material/capa + holgura + cableado estimado.
    - Metraje de bajadas/subidas y cableado estimado por grupo de salida.
    """
    doc, warnings = load_dxf_document(source)
    msp = doc.modelspace()
    unit_info = get_insunits_info(doc)
    base_factor = unit_override_factor if unit_override_factor is not None else unit_info["base_factor_to_m"]
    effective_scale = float(base_factor) * float(manual_scale_factor)

    settings = catalog.get("general_settings", {})
    default_waste_pct = float(
        waste_pct_override if waste_pct_override is not None else settings.get("default_waste_pct", 10.0)
    )

    outlet_types = catalog.get("outlet_types", [])
    outlet_by_id = {o["id"]: o for o in outlet_types}
    conduit_types = catalog.get("conduit_types", [])
    conduit_by_id = {c["id"]: c for c in conduit_types}

    manual_block_map = manual_block_map or {}
    manual_layer_map = manual_layer_map or {}
    manual_conduit_layer_map = manual_conduit_layer_map or {}

    # 1. Recolectar entidades del modelspace
    inserts: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    geometries: list[dict[str, Any]] = []

    for entity in msp:
        etype = entity.dxftype()
        layer_name = str(getattr(entity.dxf, "layer", "0") or "0")

        if etype == "INSERT":
            pos = _entity_position_xy(entity)
            attrs = _extract_insert_attribs(entity)
            inserts.append(
                {
                    "block_name": _extract_insert_name(entity),
                    "layer": layer_name,
                    "x": pos[0] if pos else 0.0,
                    "y": pos[1] if pos else 0.0,
                    "attribs": attrs,
                }
            )
        elif etype in ("TEXT", "MTEXT"):
            txt = _extract_text_value(entity)
            pos = _entity_position_xy(entity)
            if txt and pos is not None:
                texts.append(
                    {
                        "text": txt,
                        "layer": layer_name,
                        "x": pos[0],
                        "y": pos[1],
                        "used_by_insert": False,
                    }
                )
        elif etype in GEOMETRY_TYPES:
            raw_len = compute_entity_length_raw(entity)
            if raw_len > 0:
                geometries.append(
                    {
                        "etype": etype,
                        "layer": layer_name,
                        "raw_length": raw_len,
                        "length_m": raw_len * effective_scale,
                    }
                )

    # 2. Asociar textos cercanos a cada INSERT y clasificar salidas
    proximity_raw = text_proximity_m / effective_scale if effective_scale > 0 else text_proximity_m
    detected_instances: list[dict[str, Any]] = []
    unmatched_inserts_agg: dict[tuple[str, str], int] = defaultdict(int)

    for ins in inserts:
        nearby_texts: list[str] = []
        for t in texts:
            if math.hypot(t["x"] - ins["x"], t["y"] - ins["y"]) <= proximity_raw:
                nearby_texts.append(t["text"])
                t["used_by_insert"] = True

        attr_values = [f"{k}={v}" for k, v in ins["attribs"].items()] + list(ins["attribs"].values())
        combined_text = " | ".join(attr_values + nearby_texts)
        circuit_tag = _extract_circuit_tag(list(ins["attribs"].values()) + nearby_texts)

        matched_outlet_id: str | None = None
        match_source = ""

        # Mapeo manual prioritario
        if ins["block_name"] in manual_block_map and manual_block_map[ins["block_name"]] in outlet_by_id:
            matched_outlet_id = manual_block_map[ins["block_name"]]
            match_source = "mapeo_manual_bloque"
        elif ins["layer"] in manual_layer_map and manual_layer_map[ins["layer"]] in outlet_by_id:
            matched_outlet_id = manual_layer_map[ins["layer"]]
            match_source = "mapeo_manual_capa"
        else:
            best_score = 0
            for outlet in outlet_types:
                ok, score, src = _match_outlet_rule(
                    outlet,
                    block_name=ins["block_name"],
                    layer_name=ins["layer"],
                    combined_text=combined_text,
                )
                if ok and score > best_score:
                    best_score = score
                    matched_outlet_id = outlet["id"]
                    match_source = src

        if matched_outlet_id:
            detected_instances.append(
                {
                    "outlet_id": matched_outlet_id,
                    "block_name": ins["block_name"],
                    "layer": ins["layer"],
                    "x_m": ins["x"] * effective_scale,
                    "y_m": ins["y"] * effective_scale,
                    "circuit_tag": circuit_tag,
                    "tags": nearby_texts[:3],
                    "match_source": match_source,
                }
            )
        else:
            unmatched_inserts_agg[(ins["block_name"], ins["layer"])] += 1

    # Detección opcional por textos independientes (no adheridos a un bloque ya contado)
    if detect_standalone_text:
        for t in texts:
            if t["used_by_insert"]:
                continue
            matched_outlet_id = None
            best_score = 0
            for outlet in outlet_types:
                rules = outlet.get("detection_rules", {})
                if not rules.get("text_patterns"):
                    continue
                ok, score, _ = _match_outlet_rule(
                    outlet,
                    block_name="",
                    layer_name=t["layer"],
                    combined_text=t["text"],
                )
                if ok and score > best_score:
                    best_score = score
                    matched_outlet_id = outlet["id"]
            if matched_outlet_id:
                detected_instances.append(
                    {
                        "outlet_id": matched_outlet_id,
                        "block_name": "[TEXTO]",
                        "layer": t["layer"],
                        "x_m": t["x"] * effective_scale,
                        "y_m": t["y"] * effective_scale,
                        "circuit_tag": _extract_circuit_tag([t["text"]]),
                        "tags": [t["text"]],
                        "match_source": "texto_independiente",
                    }
                )

    # 3. Agregar salidas detectadas y explosionar accesorios
    outlet_agg: dict[str, dict[str, Any]] = {}
    accessories_agg: dict[tuple[str, str], dict[str, Any]] = {}

    for inst in detected_instances:
        oid = inst["outlet_id"]
        outlet_def = outlet_by_id[oid]
        if oid not in outlet_agg:
            elec = outlet_def.get("electrical", {})
            outlet_agg[oid] = {
                "outlet_id": oid,
                "name": outlet_def["name"],
                "category": outlet_def.get("category", "General"),
                "circuit_group": elec.get("circuit_group", outlet_def.get("category", "General")),
                "count": 0,
                "layers": set(),
                "blocks": set(),
                "circuit_tags": set(),
                "vertical_drop_each_m": float(elec.get("vertical_drop_m", 1.5)),
                "vertical_drop_total_m": 0.0,
            }
        entry = outlet_agg[oid]
        entry["count"] += 1
        entry["layers"].add(inst["layer"])
        entry["blocks"].add(inst["block_name"])
        if inst["circuit_tag"]:
            entry["circuit_tags"].add(inst["circuit_tag"])

    outlet_summary: list[dict[str, Any]] = []
    for oid, entry in outlet_agg.items():
        outlet_def = outlet_by_id[oid]
        count = entry["count"]
        entry["vertical_drop_total_m"] = round(count * entry["vertical_drop_each_m"], 3)
        outlet_summary.append(
            {
                "outlet_id": oid,
                "name": entry["name"],
                "category": entry["category"],
                "circuit_group": entry["circuit_group"],
                "count": count,
                "layers": sorted(entry["layers"]),
                "blocks": sorted(entry["blocks"]),
                "circuit_tags": sorted(entry["circuit_tags"]),
                "vertical_drop_each_m": entry["vertical_drop_each_m"],
                "vertical_drop_total_m": entry["vertical_drop_total_m"],
            }
        )

        for acc in outlet_def.get("accessories", []):
            acc_key = (acc["name"], acc["unit"])
            if acc_key not in accessories_agg:
                accessories_agg[acc_key] = {
                    "accessory": acc["name"],
                    "unit": acc["unit"],
                    "quantity": 0.0,
                    "sources": set(),
                }
            accessories_agg[acc_key]["quantity"] += count * float(acc.get("qty_per_outlet", 1.0))
            accessories_agg[acc_key]["sources"].add(outlet_def["name"])

    outlet_summary.sort(key=lambda x: (-x["count"], x["name"]))

    accessories_summary = [
        {
            "accessory": v["accessory"],
            "unit": v["unit"],
            "quantity": round(v["quantity"], 2),
            "used_in": ", ".join(sorted(v["sources"])),
        }
        for v in accessories_agg.values()
    ]
    accessories_summary.sort(key=lambda x: (-x["quantity"], x["accessory"]))

    # 4. Medir tuberías por tipo/capa y calcular cableado estimado
    conduit_agg: dict[tuple[str, str], dict[str, Any]] = {}
    unmapped_geom_agg: dict[str, dict[str, Any]] = {}

    for geom in geometries:
        layer_name = geom["layer"]
        matched_conduit_id: str | None = None

        if layer_name in manual_conduit_layer_map and manual_conduit_layer_map[layer_name] in conduit_by_id:
            matched_conduit_id = manual_conduit_layer_map[layer_name]
        else:
            best_score = 0
            for cond in conduit_types:
                ok, score = _match_any_pattern(layer_name, cond.get("layer_patterns", []))
                if ok and score > best_score:
                    best_score = score
                    matched_conduit_id = cond["id"]

        if matched_conduit_id:
            cond_def = conduit_by_id[matched_conduit_id]
            key = (matched_conduit_id, layer_name)
            if key not in conduit_agg:
                waste_pct = (
                    float(waste_pct_override)
                    if waste_pct_override is not None
                    else float(cond_def.get("waste_pct", default_waste_pct))
                )
                conduit_agg[key] = {
                    "conduit_id": matched_conduit_id,
                    "conduit_name": cond_def["name"],
                    "material": cond_def.get("material", "PVC"),
                    "diameter": cond_def.get("diameter", '3/4"'),
                    "layer": layer_name,
                    "entity_count": 0,
                    "raw_length_m": 0.0,
                    "waste_pct": waste_pct,
                    "bundle": cond_def.get("conductors_bundle", {"phase": 1, "neutral": 1, "ground": 1}),
                    "cost_per_m": float(cond_def.get("cost_per_m", 0.0)),
                }
            conduit_agg[key]["entity_count"] += 1
            conduit_agg[key]["raw_length_m"] += geom["length_m"]
        else:
            if layer_name not in unmapped_geom_agg:
                unmapped_geom_agg[layer_name] = {"layer": layer_name, "entity_count": 0, "length_m": 0.0}
            unmapped_geom_agg[layer_name]["entity_count"] += 1
            unmapped_geom_agg[layer_name]["length_m"] += geom["length_m"]

    conduit_summary: list[dict[str, Any]] = []
    for item in conduit_agg.values():
        raw_m = item["raw_length_m"]
        waste_mult = 1.0 + (item["waste_pct"] / 100.0)
        with_waste_m = raw_m * waste_mult
        bundle = item["bundle"]
        n_phase = int(bundle.get("phase", 1))
        n_neutral = int(bundle.get("neutral", 1))
        n_ground = int(bundle.get("ground", 1))

        phase_wire_m = with_waste_m * n_phase
        neutral_wire_m = with_waste_m * n_neutral
        ground_wire_m = with_waste_m * n_ground
        total_wire_m = phase_wire_m + neutral_wire_m + ground_wire_m

        conduit_summary.append(
            {
                "conduit_id": item["conduit_id"],
                "conduit_name": item["conduit_name"],
                "material": item["material"],
                "diameter": item["diameter"],
                "layer": item["layer"],
                "entity_count": item["entity_count"],
                "raw_length_m": round(raw_m, 2),
                "waste_pct": round(item["waste_pct"], 1),
                "length_with_waste_m": round(with_waste_m, 2),
                "conductors_spec": f"{n_phase}F+{n_neutral}N+{n_ground}T",
                "phase_wire_m": round(phase_wire_m, 2),
                "neutral_wire_m": round(neutral_wire_m, 2),
                "ground_wire_m": round(ground_wire_m, 2),
                "total_wire_m": round(total_wire_m, 2),
                "estimated_conduit_cost": round(with_waste_m * item["cost_per_m"], 2),
            }
        )
    conduit_summary.sort(key=lambda x: (-x["raw_length_m"], x["material"], x["layer"]))

    # 5. Estimación adicional de cableado por tipo de salida (bajadas/subidas + holgura)
    total_conduit_raw_m = sum(c["raw_length_m"] for c in conduit_summary)
    total_conduit_waste_m = sum(c["length_with_waste_m"] for c in conduit_summary)
    total_outlets_count = sum(o["count"] for o in outlet_summary)
    total_vertical_drops_m = sum(o["vertical_drop_total_m"] for o in outlet_summary)

    wiring_by_outlet: list[dict[str, Any]] = []
    waste_mult_global = 1.0 + (default_waste_pct / 100.0)

    for out in outlet_summary:
        oid = out["outlet_id"]
        elec = outlet_by_id[oid].get("electrical", {})
        cond = elec.get("conductors_per_circuit", {"phase": 1, "neutral": 1, "ground": 1})
        n_f = int(cond.get("phase", 1))
        n_n = int(cond.get("neutral", 1))
        n_t = int(cond.get("ground", 1))

        # Prorrateo proporcional de tubería horizontal si existe en el plano + bajadas reales de la salida
        share_ratio = (out["count"] / total_outlets_count) if total_outlets_count > 0 else 0.0
        horiz_est_m = total_conduit_raw_m * share_ratio
        drops_m = out["vertical_drop_total_m"]
        route_with_waste_m = (horiz_est_m + drops_m) * waste_mult_global

        f_m = route_with_waste_m * n_f
        n_m = route_with_waste_m * n_n
        t_m = route_with_waste_m * n_t

        wiring_by_outlet.append(
            {
                "outlet_id": oid,
                "outlet_name": out["name"],
                "circuit_group": out["circuit_group"],
                "count": out["count"],
                "wire_gauge_awg": elec.get("wire_gauge_awg", "12"),
                "horiz_prorated_m": round(horiz_est_m, 2),
                "vertical_drops_m": round(drops_m, 2),
                "route_with_waste_m": round(route_with_waste_m, 2),
                "conductors_spec": f"{n_f}F+{n_n}N+{n_t}T",
                "phase_wire_m": round(f_m, 2),
                "neutral_wire_m": round(n_m, 2),
                "ground_wire_m": round(t_m, 2),
                "total_wire_m": round(f_m + n_m + t_m, 2),
            }
        )

    unmatched_inserts = [
        {"block_name": b, "layer": l, "count": cnt}
        for (b, l), cnt in sorted(unmatched_inserts_agg.items(), key=lambda kv: (-kv[1], kv[0][0]))
    ]
    unmapped_geometry_layers = sorted(
        (
            {
                "layer": v["layer"],
                "entity_count": v["entity_count"],
                "length_m": round(v["length_m"], 2),
            }
            for v in unmapped_geom_agg.values()
        ),
        key=lambda x: (-x["length_m"], x["layer"]),
    )

    return {
        "plan_name": plan_name,
        "dxf_version": str(doc.dxfversion),
        "warnings": warnings,
        "units": {
            **unit_info,
            "applied_base_factor_to_m": base_factor,
            "manual_scale_factor": manual_scale_factor,
            "effective_scale_to_m": effective_scale,
        },
        "summary": {
            "total_outlets": total_outlets_count,
            "unique_outlet_types": len(outlet_summary),
            "total_conduit_raw_m": round(total_conduit_raw_m, 2),
            "total_conduit_with_waste_m": round(total_conduit_waste_m, 2),
            "total_vertical_drops_m": round(total_vertical_drops_m, 2),
            "total_wire_from_conduits_m": round(sum(c["total_wire_m"] for c in conduit_summary), 2),
            "total_wire_with_drops_m": round(sum(w["total_wire_m"] for w in wiring_by_outlet), 2),
            "unmatched_inserts_total": sum(u["count"] for u in unmatched_inserts),
        },
        "outlets": outlet_summary,
        "outlet_instances": detected_instances,
        "accessories": accessories_summary,
        "conduits": conduit_summary,
        "wiring_by_outlet": wiring_by_outlet,
        "unmatched_inserts": unmatched_inserts,
        "unmapped_geometry_layers": unmapped_geometry_layers,
    }
