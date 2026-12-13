"""Pruebas unitarias y de integración para el analizador eléctrico de planos DXF."""

from __future__ import annotations

import io
import math
from pathlib import Path

import ezdxf
import openpyxl

from cad_parser import inspect_dxf, parse_dxf
from catalog_manager import CatalogManager
from comparator import compare_plans
from electrical_engine import (
    calculate_electrical_study,
    compute_voltage_drop,
    figure_to_bytes,
    generate_load_diagram,
)
from exporters import export_to_excel_bytes
from sample_dxf_generator import generate_sample_plans


def test_catalog_crud_and_persistence(tmp_path: Path) -> None:
    cat_file = tmp_path / "catalog.json"
    cm = CatalogManager(cat_file)
    assert cat_file.exists()
    initial_count = len(cm.list_outlet_types())
    assert initial_count >= 6

    # Agregar salida personalizada con accesorios
    created = cm.upsert_outlet_type(
        {
            "name": "Extractor de Baño",
            "category": "Fuerza",
            "detection_rules": {
                "block_names": ["EXTR_*"],
                "layers": ["E-EXTR*"],
                "text_patterns": ["EXT-*"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 120,
                "power_unit": "W",
                "power_factor": 0.85,
                "voltage_v": 120,
                "phases": 1,
                "demand_factor": 1.0,
                "vertical_drop_m": 1.0,
                "wire_gauge_awg": "14",
            },
            "accessories": [{"name": "Cajetín sencillo", "unit": "und", "qty_per_outlet": 1}],
        }
    )
    assert created["id"] == "extractor_de_ba_o" or "extractor" in created["id"]
    assert len(cm.list_outlet_types()) == initial_count + 1

    # Recargar desde disco y verificar persistencia
    cm2 = CatalogManager(cat_file)
    assert cm2.get_outlet_type(created["id"]) is not None

    # Agregar tubería nueva (RMC)
    cond = cm2.upsert_conduit_type(
        {
            "name": 'Tubería RMC 2"',
            "material": "RMC",
            "diameter": '2"',
            "layer_patterns": ["E-TUB-RMC*"],
            "waste_pct": 5.0,
        }
    )
    assert cond["material"] == "RMC"

    # Eliminar salida
    assert cm2.delete_outlet_type(created["id"]) is True
    assert len(cm2.list_outlet_types()) == initial_count


def test_dxf_geometry_units_and_scale(tmp_path: Path) -> None:
    # Crear DXF en milímetros ($INSUNITS = 4) con LINE (10000mm = 10m) y ARC (r=1000mm, 90° = pi/2 m)
    dxf_path = tmp_path / "units_mm.dxf"
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()
    msp.add_line((0, 0), (10000, 0), dxfattribs={"layer": "E-TUB-PVC-34"})
    msp.add_arc((0, 0), radius=1000, start_angle=0, end_angle=90, dxfattribs={"layer": "E-TUB-PVC-34"})
    doc.saveas(str(dxf_path))

    cm = CatalogManager(tmp_path / "cat.json")
    parsed = parse_dxf(dxf_path, cm.catalog, waste_pct_override=0.0)
    assert len(parsed["conduits"]) == 1
    expected_m = 10.0 + (math.pi / 2.0)
    assert math.isclose(parsed["conduits"][0]["raw_length_m"], expected_m, rel_tol=1e-3)

    # Escala manual x2
    parsed_x2 = parse_dxf(dxf_path, cm.catalog, manual_scale_factor=2.0, waste_pct_override=0.0)
    assert math.isclose(parsed_x2["conduits"][0]["raw_length_m"], expected_m * 2.0, rel_tol=1e-3)


def test_sample_plans_end_to_end(tmp_path: Path) -> None:
    path_a, path_b = generate_sample_plans(tmp_path / "samples")
    cm = CatalogManager(tmp_path / "cat.json")

    insp_a = inspect_dxf(path_a)
    assert len(insp_a["blocks"]) >= 6
    assert len(insp_a["layers"]) >= 8

    parse_a = parse_dxf(path_a, cm.catalog, plan_name="Plano A")
    parse_b = parse_dxf(path_b, cm.catalog, plan_name="Plano B")

    assert parse_a["summary"]["total_outlets"] > 0
    assert parse_b["summary"]["total_outlets"] > parse_a["summary"]["total_outlets"]
    assert len(parse_a["accessories"]) > 0
    assert len(parse_a["conduits"]) == 3  # EMT, PVC, IMC

    study_a = calculate_electrical_study(parse_a, cm.catalog)
    study_b = calculate_electrical_study(parse_b, cm.catalog)

    assert study_a["panel_summary"]["demanded_kva"] > 0
    assert study_b["panel_summary"]["demanded_kva"] > study_a["panel_summary"]["demanded_kva"]

    # Verificar alerta de caída de tensión ante longitud extrema
    dv_v, dv_pct = compute_voltage_drop(
        current_a=25.0,
        length_m=120.0,
        voltage_v=120.0,
        phases=1,
        power_factor=0.9,
        awg="14",
        conductor_material="Cu",
    )
    assert dv_pct > 3.0
    assert dv_v > 3.6

    # Verificar generación de diagrama PNG/SVG
    fig = generate_load_diagram(study_b, "Plano B")
    png_bytes = figure_to_bytes(fig, "png")
    svg_bytes = figure_to_bytes(fig, "svg")
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert b"<svg" in svg_bytes

    # Comparador A vs B
    comp = compare_plans(parse_a, study_a, parse_b, study_b)
    assert comp["summary"]["delta_outlets"] > 0
    assert comp["summary"]["delta_demanded_kva"] > 0

    # Exportador Excel
    xlsx_bytes = export_to_excel_bytes(parse_b, study_b, comp, diagram_png_bytes=png_bytes)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert "Resumen Ejecutivo" in wb.sheetnames
    assert "Cuadro de Cargas" in wb.sheetnames
    assert "Comparativa A vs B" in wb.sheetnames
    assert "Diagrama de Carga" in wb.sheetnames
