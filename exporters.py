"""Exportación de resultados a Excel (.xlsx), CSV y diagramas PNG/SVG."""

from __future__ import annotations

import io
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
SUBTITLE_FONT = Font(name="Calibri", size=10, italic=True, color="475569")
TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="0F172A")
ALERT_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
OK_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _write_df_to_sheet(
    ws: Any,
    title: str,
    df: pd.DataFrame,
    *,
    status_col_name: str | None = None,
) -> None:
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws.row_dimensions[1].height = 24

    if df.empty:
        ws["A3"] = "Sin registros disponibles."
        ws["A3"].font = SUBTITLE_FONT
        return

    start_row = 3
    headers = list(df.columns)
    for col_idx, col_name in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=str(col_name))
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[start_row].height = 24

    status_col_idx = headers.index(status_col_name) + 1 if status_col_name and status_col_name in headers else None

    for r_offset, row_vals in enumerate(df.itertuples(index=False, name=None), start=1):
        excel_row = start_row + r_offset
        for c_idx, val in enumerate(row_vals, start=1):
            clean_val = ", ".join(val) if isinstance(val, (list, tuple, set)) else val
            cell = ws.cell(row=excel_row, column=c_idx, value=clean_val)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(
                horizontal="right" if isinstance(clean_val, (int, float)) else "left",
                vertical="center",
            )
            if status_col_idx and c_idx == status_col_idx:
                s_val = str(clean_val).upper()
                if s_val in ("ALERTA", "AUMENTÓ", "NUEVO"):
                    cell.fill = ALERT_FILL
                elif s_val in ("OK", "SIN CAMBIO"):
                    cell.fill = OK_FILL

    # Ajuste automático de ancho de columnas
    for col_idx, col_name in enumerate(headers, start=1):
        max_len = len(str(col_name))
        for r_idx in range(start_row + 1, start_row + len(df) + 1):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(len(str(val)), 48))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, max_len + 4)


def build_dataframes(
    parse_result: dict[str, Any],
    electrical_study: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
) -> dict[str, pd.DataFrame]:
    """Construye DataFrames limpios listos para Streamlit, CSV y Excel."""
    outlets_df = pd.DataFrame(parse_result.get("outlets", []))
    if not outlets_df.empty:
        outlets_df = outlets_df.rename(
            columns={
                "outlet_id": "ID",
                "name": "Tipo de Salida",
                "category": "Categoría",
                "circuit_group": "Grupo Circuito",
                "count": "Cantidad",
                "layers": "Capas",
                "blocks": "Bloques",
                "circuit_tags": "Tags Circuito",
                "vertical_drop_each_m": "Bajada c/u (m)",
                "vertical_drop_total_m": "Bajada Total (m)",
            }
        )

    accessories_df = pd.DataFrame(parse_result.get("accessories", []))
    if not accessories_df.empty:
        accessories_df = accessories_df.rename(
            columns={
                "accessory": "Accesorio / Material",
                "unit": "Unidad",
                "quantity": "Cantidad Total",
                "used_in": "Asociado a",
            }
        )

    conduits_df = pd.DataFrame(parse_result.get("conduits", []))
    if not conduits_df.empty:
        conduits_df = conduits_df.rename(
            columns={
                "conduit_id": "ID Tubería",
                "conduit_name": "Descripción Tubería",
                "material": "Material",
                "diameter": "Diámetro",
                "layer": "Capa DXF",
                "entity_count": "Tramos",
                "raw_length_m": "Longitud Real (m)",
                "waste_pct": "Desperdicio (%)",
                "length_with_waste_m": "Longitud c/ Holgura (m)",
                "conductors_spec": "Conductores",
                "phase_wire_m": "Cable Fase (m)",
                "neutral_wire_m": "Cable Neutro (m)",
                "ground_wire_m": "Cable Tierra (m)",
                "total_wire_m": "Cable Total (m)",
                "estimated_conduit_cost": "Costo Est. Tubería",
            }
        )

    wiring_df = pd.DataFrame(parse_result.get("wiring_by_outlet", []))
    if not wiring_df.empty:
        wiring_df = wiring_df.rename(
            columns={
                "outlet_id": "ID",
                "outlet_name": "Tipo de Salida",
                "circuit_group": "Grupo",
                "count": "Salidas",
                "wire_gauge_awg": "Calibre AWG",
                "horiz_prorated_m": "Horizontal Est. (m)",
                "vertical_drops_m": "Bajadas/Subidas (m)",
                "route_with_waste_m": "Ruta c/ Holgura (m)",
                "conductors_spec": "Hilos",
                "phase_wire_m": "Fase (m)",
                "neutral_wire_m": "Neutro (m)",
                "ground_wire_m": "Tierra (m)",
                "total_wire_m": "Total Cable (m)",
            }
        )

    circuits_df = pd.DataFrame()
    if electrical_study:
        circuits_df = pd.DataFrame(electrical_study.get("circuits", []))
        if not circuits_df.empty:
            circuits_df = circuits_df[
                [
                    "circuit_id",
                    "tag",
                    "description",
                    "outlets_count",
                    "phases",
                    "voltage_v",
                    "assigned_phases",
                    "installed_kw",
                    "demanded_kw",
                    "demanded_kva",
                    "current_a",
                    "design_current_a",
                    "breaker",
                    "wire_awg",
                    "recommended_awg",
                    "length_m",
                    "voltage_drop_v",
                    "voltage_drop_pct",
                    "total_voltage_drop_pct",
                    "status",
                ]
            ].rename(
                columns={
                    "circuit_id": "Circuito",
                    "tag": "Tag",
                    "description": "Carga / Salida",
                    "outlets_count": "Salidas",
                    "phases": "Fases",
                    "voltage_v": "Tensión (V)",
                    "assigned_phases": "Fases Asig.",
                    "installed_kw": "P. Inst (kW)",
                    "demanded_kw": "P. Dem (kW)",
                    "demanded_kva": "S. Dem (kVA)",
                    "current_a": "I. Dem (A)",
                    "design_current_a": "I. Diseño (A)",
                    "breaker": "Breaker",
                    "wire_awg": "Calibre (AWG)",
                    "recommended_awg": "AWG Sug.",
                    "length_m": "Long. (m)",
                    "voltage_drop_v": "ΔV (V)",
                    "voltage_drop_pct": "ΔV Ramal (%)",
                    "total_voltage_drop_pct": "ΔV Total (%)",
                    "status": "Estado",
                }
            )

    dfs: dict[str, pd.DataFrame] = {
        "outlets": outlets_df,
        "accessories": accessories_df,
        "conduits": conduits_df,
        "wiring": wiring_df,
        "circuits": circuits_df,
    }

    if comparison:
        dfs["comp_outlets"] = pd.DataFrame(comparison.get("outlets_diff", []))
        dfs["comp_accessories"] = pd.DataFrame(comparison.get("accessories_diff", []))
        dfs["comp_conduits"] = pd.DataFrame(comparison.get("conduits_diff", []))
        dfs["comp_electrical"] = pd.DataFrame(comparison.get("electrical_diff", []))

    return dfs


def export_to_excel_bytes(
    parse_result: dict[str, Any],
    electrical_study: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
    diagram_png_bytes: bytes | None = None,
) -> bytes:
    """Genera un archivo Excel (.xlsx) multipestaña con formato profesional."""
    wb = Workbook()
    ws_resumen = wb.active
    ws_resumen.title = "Resumen Ejecutivo"

    summary = parse_result.get("summary", {})
    units = parse_result.get("units", {})
    panel = (electrical_study or {}).get("panel_summary", {})

    resumen_rows = [
        {"Indicador": "Nombre del Plano", "Valor": parse_result.get("plan_name", "Plano")},
        {"Indicador": "Versión DXF", "Valor": parse_result.get("dxf_version", "-")},
        {"Indicador": "Unidades DXF ($INSUNITS)", "Valor": units.get("insunits_label", "-")},
        {"Indicador": "Factor efectivo a metros", "Valor": units.get("effective_scale_to_m", 1.0)},
        {"Indicador": "Total salidas detectadas", "Valor": summary.get("total_outlets", 0)},
        {"Indicador": "Tubería real total (m)", "Valor": summary.get("total_conduit_raw_m", 0.0)},
        {"Indicador": "Tubería con holgura (m)", "Valor": summary.get("total_conduit_with_waste_m", 0.0)},
        {"Indicador": "Bajadas/subidas totales (m)", "Valor": summary.get("total_vertical_drops_m", 0.0)},
        {"Indicador": "Cableado total desde tuberías (m)", "Valor": summary.get("total_wire_from_conduits_m", 0.0)},
        {"Indicador": "Cableado total c/ bajadas (m)", "Valor": summary.get("total_wire_with_drops_m", 0.0)},
    ]
    if panel:
        resumen_rows.extend(
            [
                {"Indicador": "Potencia Instalada (kW)", "Valor": panel.get("installed_kw", 0.0)},
                {"Indicador": "Potencia Demandada (kW)", "Valor": panel.get("demanded_kw", 0.0)},
                {"Indicador": "Potencia Aparente Demandada (kVA)", "Valor": panel.get("demanded_kva", 0.0)},
                {"Indicador": "Corriente Total Tablero (A)", "Valor": panel.get("total_current_a", 0.0)},
                {"Indicador": "Totalizador Sugerido", "Valor": panel.get("main_breaker", "-")},
                {"Indicador": "Acometida Sugerida (AWG)", "Valor": panel.get("main_feeder_awg", "-")},
                {"Indicador": "Polos Usados / Tablero Sugerido", "Valor": f"{panel.get('used_poles', 0)} / {panel.get('recommended_panel_spaces', 0)} espacios"},
                {"Indicador": "Caída de Tensión Máx. Ramal (%)", "Valor": panel.get("max_branch_dv_pct", 0.0)},
                {"Indicador": "Desbalance de Fases (%)", "Valor": panel.get("phase_imbalance_pct", 0.0)},
            ]
        )

    _write_df_to_sheet(
        ws_resumen,
        f"Resumen Ejecutivo — {parse_result.get('plan_name', 'Plano')}",
        pd.DataFrame(resumen_rows),
    )

    dfs = build_dataframes(parse_result, electrical_study, comparison)

    _write_df_to_sheet(wb.create_sheet("Conteo de Salidas"), "Conteo de Salidas Eléctricas", dfs["outlets"])
    _write_df_to_sheet(wb.create_sheet("Lista de Accesorios"), "Listado de Accesorios por Salida", dfs["accessories"])
    _write_df_to_sheet(wb.create_sheet("Tuberías y Cableado"), "Metraje de Tuberías y Cableado", dfs["conduits"])
    _write_df_to_sheet(wb.create_sheet("Cableado por Salida"), "Estimación de Cableado por Salida", dfs["wiring"])

    if not dfs["circuits"].empty:
        _write_df_to_sheet(
            wb.create_sheet("Cuadro de Cargas"),
            "Cuadro de Cargas y Caída de Tensión",
            dfs["circuits"],
            status_col_name="Estado",
        )

    if comparison:
        ws_comp = wb.create_sheet("Comparativa A vs B")
        _write_df_to_sheet(
            ws_comp,
            f"Comparativa Eléctrica: {comparison.get('plan_a_name')} vs {comparison.get('plan_b_name')}",
            dfs["comp_electrical"],
            status_col_name="status",
        )
        _write_df_to_sheet(
            wb.create_sheet("Comparativa Salidas"),
            "Diferencias en Salidas",
            dfs["comp_outlets"],
            status_col_name="status",
        )
        _write_df_to_sheet(
            wb.create_sheet("Comparativa Tuberías"),
            "Diferencias en Tuberías y Cableado",
            dfs["comp_conduits"],
            status_col_name="status",
        )

    if diagram_png_bytes:
        ws_diag = wb.create_sheet("Diagrama de Carga")
        ws_diag["A1"] = "Diagrama Unifilar y Balance de Cargas"
        ws_diag["A1"].font = TITLE_FONT
        img_stream = io.BytesIO(diagram_png_bytes)
        xl_img = XLImage(img_stream)
        xl_img.width = 980
        xl_img.height = 560
        ws_diag.add_image(xl_img, "A3")

    out_buf = io.BytesIO()
    wb.save(out_buf)
    out_buf.seek(0)
    return out_buf.getvalue()


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Convierte un DataFrame a CSV codificado en UTF-8 con BOM (compatible con Excel en español)."""
    return df.to_csv(index=False).encode("utf-8-sig")
