"""Aplicación web local en Streamlit para análisis, conteo, cálculo eléctrico
y comparación de planos AutoCAD (DXF).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from cad_parser import inspect_dxf, parse_dxf
from catalog_manager import CatalogManager, parse_pattern_list, slugify_id
from comparator import compare_plans
from electrical_engine import (
    AWG_ORDER,
    calculate_electrical_study,
    figure_to_bytes,
    generate_load_diagram,
)
from exporters import build_dataframes, dataframe_to_csv_bytes, export_to_excel_bytes
from sample_dxf_generator import SAMPLES_DIR, generate_sample_plans

st.set_page_config(
    page_title="PlanosDXF — Conteo y Cálculo Eléctrico",
    layout="wide",
    initial_sidebar_state="expanded",
)

UNIT_OVERRIDE_OPTIONS: dict[str, float | None] = {
    "Automático ($INSUNITS del DXF)": None,
    "Metros (1.0 m/u)": 1.0,
    "Centímetros (0.01 m/u)": 0.01,
    "Milímetros (0.001 m/u)": 0.001,
    "Pies (0.3048 m/u)": 0.3048,
    "Pulgadas (0.0254 m/u)": 0.0254,
}


def _get_catalog_manager() -> CatalogManager:
    if "catalog_manager" not in st.session_state:
        st.session_state["catalog_manager"] = CatalogManager()
    return st.session_state["catalog_manager"]


def _style_status_df(df: pd.DataFrame, col: str = "status"):
    if df.empty or col not in df.columns:
        return df

    def _color_cell(val: Any) -> str:
        s = str(val).upper()
        if s in ("ALERTA", "ELIMINADO"):
            return "background-color: #FEE2E2; color: #991B1B; font-weight: bold;"
        if s in ("AUMENTÓ", "NUEVO"):
            return "background-color: #FEF3C7; color: #92400E; font-weight: bold;"
        if s == "DISMINUYÓ":
            return "background-color: #DBEAFE; color: #1E40AF; font-weight: bold;"
        if s in ("OK", "SIN CAMBIO"):
            return "background-color: #DCFCE7; color: #166534; font-weight: bold;"
        return ""

    return df.style.map(_color_cell, subset=[col])


def main() -> None:
    cm = _get_catalog_manager()
    catalog = cm.catalog
    settings = catalog.get("general_settings", {})

    st.title("Analizador Eléctrico de Planos DXF")
    st.caption(
        "Conteo configurable de salidas y accesorios, metraje real de tuberías (PVC/EMT/IMC), "
        "cálculo de caída de tensión, breakers, diagramas de carga y comparador Plano A vs. Plano B."
    )

    # ------------------------------------------------------------------
    # SIDEBAR: Carga de DXF y parámetros de escala/lectura
    # ------------------------------------------------------------------
    with st.sidebar:
        st.header("1. Plano DXF Principal")
        uploaded_dxf = st.file_uploader(
            "Subir archivo .dxf",
            type=["dxf"],
            key="main_dxf_uploader",
            help="Soporta planos DXF ASCII o binarios generados en AutoCAD / LibreCAD / BricsCAD.",
        )

        if st.button("Generar y cargar plano de prueba (A)", width="stretch"):
            path_a, _ = generate_sample_plans(SAMPLES_DIR)
            st.session_state["sample_main_bytes"] = path_a.read_bytes()
            st.session_state["sample_main_name"] = path_a.name
            st.success(f"Cargado: {path_a.name}")

        st.divider()
        st.header("2. Unidades y Escala")
        unit_label = st.selectbox("Unidades de dibujo", list(UNIT_OVERRIDE_OPTIONS.keys()), index=0)
        unit_override = UNIT_OVERRIDE_OPTIONS[unit_label]
        manual_scale = st.number_input(
            "Factor de escala manual",
            min_value=0.0001,
            max_value=10000.0,
            value=1.0,
            step=0.1,
            format="%.4f",
            help="Multiplica las unidades del plano (ej. 0.01 si el plano está escalado 1:100).",
        )

        st.divider()
        st.header("3. Opciones de Detección")
        use_custom_waste = st.checkbox("Sobrescribir desperdicio (%) global", value=False)
        waste_override: float | None = None
        if use_custom_waste:
            waste_override = st.slider(
                "Desperdicio / holgura (%)",
                min_value=0.0,
                max_value=35.0,
                value=float(settings.get("default_waste_pct", 10.0)),
                step=1.0,
            )

        text_prox = st.slider(
            "Radio de textos asociados (m)",
            min_value=0.2,
            max_value=5.0,
            value=1.8,
            step=0.2,
        )
        detect_standalone_text = st.checkbox(
            "Detectar textos independientes como salidas",
            value=False,
            help="Útil si el plano usa textos (ej. 'AC-01', 'UPS') sin bloques INSERT.",
        )

        st.divider()
        st.caption(
            f"Catálogo activo: **{len(cm.list_outlet_types())}** salidas | "
            f"**{len(cm.list_conduit_types())}** tuberías"
        )

    # Resolver fuente del DXF principal
    main_source: bytes | None = None
    main_name: str = ""
    if uploaded_dxf is not None:
        main_source = uploaded_dxf.getvalue()
        main_name = uploaded_dxf.name
    elif "sample_main_bytes" in st.session_state:
        main_source = st.session_state["sample_main_bytes"]
        main_name = st.session_state.get("sample_main_name", "plano_a_oficina_base.dxf")

    # Ejecutar inspección y parseo si hay un DXF cargado
    inspect_result: dict[str, Any] | None = None
    parse_result: dict[str, Any] | None = None
    if main_source is not None:
        try:
            inspect_result = inspect_dxf(
                main_source,
                unit_override_factor=unit_override,
                manual_scale_factor=manual_scale,
            )
            parse_result = parse_dxf(
                main_source,
                catalog,
                plan_name=main_name,
                unit_override_factor=unit_override,
                manual_scale_factor=manual_scale,
                waste_pct_override=waste_override,
                text_proximity_m=text_prox,
                detect_standalone_text=detect_standalone_text,
            )
        except Exception as exc:
            st.error(f"Error al procesar el archivo DXF `{main_name}`: {exc}")

    # ------------------------------------------------------------------
    # PESTAÑAS PRINCIPALES
    # ------------------------------------------------------------------
    tab_inspector, tab_catalog, tab_calc, tab_compare = st.tabs(
        [
            "Inspector y Conteo",
            "Catálogo y Accesorios",
            "Cálculo y Diagrama de Carga",
            "Comparador y Exportar Excel",
        ]
    )

    # ==================================================================
    # TAB 1: INSPECTOR Y CONTEO
    # ==================================================================
    with tab_inspector:
        if parse_result is None or inspect_result is None:
            st.info(
                "Sube un archivo `.dxf` en la barra lateral o haz clic en "
                "**«Generar y cargar plano de prueba (A)»** para comenzar."
            )
        else:
            for w in parse_result.get("warnings", []):
                st.warning(w)

            uinfo = parse_result["units"]
            summ = parse_result["summary"]
            st.subheader(f"Plano: `{parse_result['plan_name']}` ({parse_result['dxf_version']})")
            st.caption(
                f"Unidades DXF: **{uinfo['insunits_label']}** | "
                f"Factor efectivo a metros: **{uinfo['effective_scale_to_m']:.6g} m/u**"
            )

            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Salidas detectadas", summ["total_outlets"])
            c2.metric("Tubería real", f"{summ['total_conduit_raw_m']:.2f} m")
            c3.metric("Tubería c/ holgura", f"{summ['total_conduit_with_waste_m']:.2f} m")
            c4.metric("Bajadas/subidas", f"{summ['total_vertical_drops_m']:.2f} m")
            c5.metric("Cableado est. (c/ bajadas)", f"{summ['total_wire_with_drops_m']:.2f} m")

            sub_counts, sub_conduits, sub_raw = st.tabs(
                [
                    "Salidas y Accesorios",
                    "Tuberías y Cableado",
                    "Inspector Capas/Bloques DXF",
                ]
            )

            with sub_counts:
                dfs = build_dataframes(parse_result)
                col_l, col_r = st.columns([1.15, 1.0])
                with col_l:
                    st.markdown("#### Conteo de Salidas Eléctricas")
                    if dfs["outlets"].empty:
                        st.warning("No se detectaron salidas con las reglas actuales del catálogo.")
                    else:
                        st.dataframe(dfs["outlets"], width="stretch", hide_index=True)
                        st.download_button(
                            "Descargar salidas (CSV)",
                            data=dataframe_to_csv_bytes(dfs["outlets"]),
                            file_name=f"{Path(main_name).stem}_salidas.csv",
                            mime="text/csv",
                        )

                with col_r:
                    st.markdown("#### Explosión de Accesorios")
                    if dfs["accessories"].empty:
                        st.info("Sin accesorios calculados.")
                    else:
                        st.dataframe(dfs["accessories"], width="stretch", hide_index=True)
                        st.download_button(
                            "Descargar accesorios (CSV)",
                            data=dataframe_to_csv_bytes(dfs["accessories"]),
                            file_name=f"{Path(main_name).stem}_accesorios.csv",
                            mime="text/csv",
                        )

                if parse_result["unmatched_inserts"]:
                    st.divider()
                    st.markdown("#### Bloques (`INSERT`) no mapeados en el catálogo")
                    unm_df = pd.DataFrame(parse_result["unmatched_inserts"])
                    st.dataframe(unm_df, width="stretch", hide_index=True)

                    with st.expander("Mapear un bloque detectado hacia el catálogo"):
                        outlets_list = cm.list_outlet_types()
                        if outlets_list:
                            block_choices = [u["block_name"] for u in parse_result["unmatched_inserts"]]
                            sel_blk = st.selectbox("Bloque DXF sin mapear", block_choices, key="map_unm_blk")
                            sel_out = st.selectbox(
                                "Asignar a tipo de salida",
                                outlets_list,
                                format_func=lambda x: f"{x['name']} ({x['id']})",
                                key="map_unm_out",
                            )
                            if st.button("Guardar regla de bloque en catálogo", key="btn_save_blk_rule"):
                                cm.add_pattern_to_outlet(sel_out["id"], block_pattern=sel_blk)
                                st.success(f"Bloque `{sel_blk}` agregado a `{sel_out['name']}`.")
                                st.rerun()

            with sub_conduits:
                dfs = build_dataframes(parse_result)
                st.markdown("#### Metraje de Tuberías por Capa / Material (PVC, EMT, IMC, etc.)")
                if dfs["conduits"].empty:
                    st.warning("No se detectaron capas de tubería coincidentes con el catálogo.")
                else:
                    st.dataframe(dfs["conduits"], width="stretch", hide_index=True)
                    st.download_button(
                        "Descargar tuberías (CSV)",
                        data=dataframe_to_csv_bytes(dfs["conduits"]),
                        file_name=f"{Path(main_name).stem}_tuberias.csv",
                        mime="text/csv",
                    )

                    # Gráfico resumen por material
                    cond_df_raw = pd.DataFrame(parse_result["conduits"])
                    by_mat = cond_df_raw.groupby("material", as_index=False)[
                        ["raw_length_m", "length_with_waste_m", "total_wire_m"]
                    ].sum()
                    st.bar_chart(by_mat.set_index("material")[["raw_length_m", "length_with_waste_m"]])

                st.markdown("#### Estimación de Cableado por Tipo de Salida (incluye bajadas/subidas y holgura)")
                if not dfs["wiring"].empty:
                    st.dataframe(dfs["wiring"], width="stretch", hide_index=True)
                    st.download_button(
                        "Descargar cableado por salida (CSV)",
                        data=dataframe_to_csv_bytes(dfs["wiring"]),
                        file_name=f"{Path(main_name).stem}_cableado.csv",
                        mime="text/csv",
                    )

                if parse_result["unmapped_geometry_layers"]:
                    with st.expander("Capas geométricas no mapeadas como tubería (ej. muros arquitectónicos)"):
                        st.dataframe(
                            pd.DataFrame(parse_result["unmapped_geometry_layers"]),
                            width="stretch",
                            hide_index=True,
                        )
                        conduits_list = cm.list_conduit_types()
                        if conduits_list:
                            layer_choices = [u["layer"] for u in parse_result["unmapped_geometry_layers"]]
                            sel_layer = st.selectbox("Capa DXF", layer_choices, key="map_unm_geom_layer")
                            sel_cond = st.selectbox(
                                "Asociar a tipo de tubería",
                                conduits_list,
                                format_func=lambda x: f"{x['name']} ({x['material']})",
                                key="map_unm_cond",
                            )
                            if st.button("Guardar capa en catálogo de tuberías", key="btn_save_cond_layer"):
                                cm.add_layer_to_conduit(sel_cond["id"], sel_layer)
                                st.success(f"Capa `{sel_layer}` agregada a `{sel_cond['name']}`.")
                                st.rerun()

            with sub_raw:
                col_a, col_b = st.columns(2)
                with col_a:
                    st.markdown("#### Capas del DXF")
                    st.dataframe(pd.DataFrame(inspect_result["layers"]), width="stretch", hide_index=True)
                with col_b:
                    st.markdown("#### Bloques (`INSERT`) del DXF")
                    st.dataframe(pd.DataFrame(inspect_result["blocks"]), width="stretch", hide_index=True)

                st.markdown(f"#### Entidades totales: `{inspect_result['entity_counts']}`")
                if inspect_result["texts_sample"]:
                    with st.expander(f"Muestra de textos DXF ({inspect_result['total_texts']} encontrados)"):
                        st.dataframe(pd.DataFrame(inspect_result["texts_sample"]), width="stretch", hide_index=True)

    # ==================================================================
    # TAB 2: CATÁLOGO Y ACCESORIOS
    # ==================================================================
    with tab_catalog:
        cat_outlets, cat_conduits, cat_settings = st.tabs(
            [
                "Salidas y Accesorios",
                "Tuberías (PVC / EMT / IMC)",
                "Parámetros Generales y JSON",
            ]
        )

        # --- Subtab Salidas y Accesorios ---
        with cat_outlets:
            outlets = cm.list_outlet_types()
            mode_options = ["+ Crear nuevo tipo de salida"] + [o["id"] for o in outlets]
            outlet_name_map = {o["id"]: f"{o['name']} [{o['category']}]" for o in outlets}

            selected_mode = st.selectbox(
                "Selecciona una salida para editar o crea una nueva",
                mode_options,
                format_func=lambda x: x if x.startswith("+ ") else outlet_name_map.get(x, x),
                key="cat_outlet_selector",
            )

            is_new = selected_mode.startswith("+ ")
            current = (
                {
                    "id": "",
                    "name": "",
                    "category": "General",
                    "detection_rules": {
                        "block_names": [],
                        "layers": [],
                        "text_patterns": [],
                        "match_mode": "any",
                    },
                    "electrical": {
                        "power_value": 180.0,
                        "power_unit": "VA",
                        "power_factor": 0.9,
                        "voltage_v": 120.0,
                        "phases": 1,
                        "demand_factor": 1.0,
                        "continuous_load": False,
                        "vertical_drop_m": 1.5,
                        "circuit_group": "General",
                        "wire_gauge_awg": "12",
                        "conductors_per_circuit": {"phase": 1, "neutral": 1, "ground": 1},
                    },
                    "accessories": [{"name": "Caja rectangular", "unit": "und", "qty_per_outlet": 1.0}],
                }
                if is_new
                else cm.get_outlet_type(selected_mode)
            )

            if current:
                rules = current["detection_rules"]
                elec = current["electrical"]
                cond_c = elec.get("conductors_per_circuit", {"phase": 1, "neutral": 1, "ground": 1})

                with st.form("outlet_editor_form"):
                    st.markdown("#### Datos generales y reglas de detección DXF")
                    r1c1, r1c2, r1c3 = st.columns(3)
                    o_name = r1c1.text_input("Nombre de la salida*", value=current["name"])
                    o_id = r1c2.text_input(
                        "ID único (slug)",
                        value=current["id"],
                        disabled=not is_new,
                        help="Si se deja vacío al crear, se genera automáticamente.",
                    )
                    o_cat = r1c3.text_input("Categoría", value=current["category"])

                    r2c1, r2c2, r2c3, r2c4 = st.columns([1.2, 1.2, 1.0, 0.8])
                    o_blocks = r2c1.text_input(
                        "Patrones de bloque (separados por coma)",
                        value=", ".join(rules.get("block_names", [])),
                        help="Soporta comodines * (ej. LUM_*, TOMA_UPS*).",
                    )
                    o_layers = r2c2.text_input(
                        "Patrones de capa (separados por coma)",
                        value=", ".join(rules.get("layers", [])),
                    )
                    o_texts = r2c3.text_input(
                        "Patrones de texto/tag",
                        value=", ".join(rules.get("text_patterns", [])),
                    )
                    match_modes = ["any", "all", "block_only", "layer_only", "text_only"]
                    cur_mm = rules.get("match_mode", "any")
                    o_mm = r2c4.selectbox(
                        "Modo match",
                        match_modes,
                        index=match_modes.index(cur_mm) if cur_mm in match_modes else 0,
                    )

                    st.markdown("#### Parámetros eléctricos y cableado")
                    e1, e2, e3, e4, e5 = st.columns(5)
                    p_val = e1.number_input("Potencia nominal", min_value=0.0, value=float(elec.get("power_value", 0.0)), step=10.0)
                    p_unit = e2.selectbox("Unidad", ["W", "VA"], index=0 if elec.get("power_unit", "W") == "W" else 1)
                    pf_val = e3.number_input("Factor de potencia", min_value=0.1, max_value=1.0, value=float(elec.get("power_factor", 0.9)), step=0.05)
                    v_val = e4.number_input("Tensión (V)", min_value=12.0, max_value=1000.0, value=float(elec.get("voltage_v", 120.0)), step=1.0)
                    ph_val = e5.selectbox("Fases", [1, 2, 3], index=[1, 2, 3].index(int(elec.get("phases", 1))))

                    f1, f2, f3, f4, f5 = st.columns(5)
                    df_val = f1.number_input("Factor de demanda", min_value=0.0, max_value=1.0, value=float(elec.get("demand_factor", 1.0)), step=0.05)
                    cont_val = f2.checkbox("Carga continua (125%)", value=bool(elec.get("continuous_load", False)))
                    drop_val = f3.number_input("Bajada/subida (m/salida)", min_value=0.0, max_value=20.0, value=float(elec.get("vertical_drop_m", 1.5)), step=0.1)
                    grp_val = f4.text_input("Grupo de circuito", value=elec.get("circuit_group", "General"))
                    cur_awg = str(elec.get("wire_gauge_awg", "12"))
                    awg_val = f5.selectbox("Calibre AWG", AWG_ORDER, index=AWG_ORDER.index(cur_awg) if cur_awg in AWG_ORDER else 1)

                    h1, h2, h3 = st.columns(3)
                    n_f = h1.number_input("Hilos Fase por circuito", min_value=1, max_value=4, value=int(cond_c.get("phase", 1)))
                    n_n = h2.number_input("Hilos Neutro por circuito", min_value=0, max_value=2, value=int(cond_c.get("neutral", 1)))
                    n_t = h3.number_input("Hilos Tierra por circuito", min_value=0, max_value=2, value=int(cond_c.get("ground", 1)))

                    st.markdown("#### Accesorios por cada salida (agrega, edita o elimina filas)")
                    acc_df = pd.DataFrame(current.get("accessories", []))
                    if acc_df.empty:
                        acc_df = pd.DataFrame([{"name": "", "unit": "und", "qty_per_outlet": 1.0}])

                    edited_acc_df = st.data_editor(
                        acc_df,
                        num_rows="dynamic",
                        width="stretch",
                        column_config={
                            "name": st.column_config.TextColumn("Nombre del accesorio", required=False),
                            "unit": st.column_config.TextColumn("Unidad (und, m, etc.)", default="und"),
                            "qty_per_outlet": st.column_config.NumberColumn("Cantidad por salida", min_value=0.0, step=0.5, default=1.0),
                        },
                        key=f"acc_editor_{selected_mode}",
                    )

                    submitted = st.form_submit_button("Guardar tipo de salida y accesorios", type="primary")
                    if submitted:
                        if not o_name.strip():
                            st.error("El nombre de la salida es obligatorio.")
                        else:
                            clean_acc = []
                            for _, row in edited_acc_df.iterrows():
                                aname = str(row.get("name", "") or "").strip()
                                if aname:
                                    clean_acc.append(
                                        {
                                            "name": aname,
                                            "unit": str(row.get("unit", "und") or "und").strip(),
                                            "qty_per_outlet": float(row.get("qty_per_outlet") or 0.0),
                                        }
                                    )
                            payload = {
                                "id": (o_id.strip() if is_new and o_id.strip() else (slugify_id(o_name) if is_new else current["id"])),
                                "name": o_name.strip(),
                                "category": o_cat.strip() or "General",
                                "detection_rules": {
                                    "block_names": parse_pattern_list(o_blocks),
                                    "layers": parse_pattern_list(o_layers),
                                    "text_patterns": parse_pattern_list(o_texts),
                                    "match_mode": o_mm,
                                },
                                "electrical": {
                                    "power_value": p_val,
                                    "power_unit": p_unit,
                                    "power_factor": pf_val,
                                    "voltage_v": v_val,
                                    "phases": ph_val,
                                    "demand_factor": df_val,
                                    "continuous_load": cont_val,
                                    "vertical_drop_m": drop_val,
                                    "circuit_group": grp_val.strip() or "General",
                                    "wire_gauge_awg": awg_val,
                                    "conductors_per_circuit": {"phase": int(n_f), "neutral": int(n_n), "ground": int(n_t)},
                                },
                                "accessories": clean_acc,
                            }
                            saved = cm.upsert_outlet_type(payload)
                            st.success(f"Salida `{saved['name']}` guardada en `catalog.json`.")
                            st.rerun()

                if not is_new:
                    if st.button("Eliminar este tipo de salida", key=f"del_out_{current['id']}"):
                        cm.delete_outlet_type(current["id"])
                        st.warning(f"Salida `{current['name']}` eliminada.")
                        st.rerun()

        # --- Subtab Tuberías (PVC, EMT, IMC, etc.) ---
        with cat_conduits:
            conduits = cm.list_conduit_types()
            c_options = ["+ Crear nuevo tipo de tubería"] + [c["id"] for c in conduits]
            c_name_map = {c["id"]: f"{c['name']} [{c['material']} {c['diameter']}]" for c in conduits}

            sel_c_mode = st.selectbox(
                "Selecciona un tipo de tubería o crea uno nuevo",
                c_options,
                format_func=lambda x: x if x.startswith("+ ") else c_name_map.get(x, x),
                key="cat_conduit_selector",
            )
            is_new_c = sel_c_mode.startswith("+ ")
            cur_c = (
                {
                    "id": "",
                    "name": "",
                    "material": "PVC",
                    "diameter": '3/4"',
                    "layer_patterns": [],
                    "waste_pct": 10.0,
                    "default_circuit_type": "General",
                    "conductors_bundle": {"phase": 1, "neutral": 1, "ground": 1},
                    "cost_per_m": 0.0,
                }
                if is_new_c
                else cm.get_conduit_type(sel_c_mode)
            )

            if cur_c:
                bundle = cur_c.get("conductors_bundle", {"phase": 1, "neutral": 1, "ground": 1})
                with st.form("conduit_editor_form"):
                    cc1, cc2, cc3, cc4 = st.columns([1.4, 0.8, 0.8, 1.0])
                    c_name = cc1.text_input("Nombre de tubería*", value=cur_c["name"])
                    c_mat = cc2.text_input("Material (PVC, EMT, IMC, ...)", value=cur_c["material"])
                    c_diam = cc3.text_input("Diámetro", value=cur_c["diameter"])
                    c_id = cc4.text_input("ID único", value=cur_c["id"], disabled=not is_new_c)

                    cc5, cc6, cc7 = st.columns([1.6, 0.7, 0.7])
                    c_layers = cc5.text_input(
                        "Patrones de capas DXF (separados por coma)",
                        value=", ".join(cur_c.get("layer_patterns", [])),
                    )
                    c_waste = cc6.number_input("Desperdicio (%)", min_value=0.0, max_value=50.0, value=float(cur_c.get("waste_pct", 10.0)), step=1.0)
                    c_cost = cc7.number_input("Costo est. / m", min_value=0.0, value=float(cur_c.get("cost_per_m", 0.0)), step=0.5)

                    cb1, cb2, cb3, cb4 = st.columns(4)
                    c_type_desc = cb1.text_input("Uso / Circuito típico", value=cur_c.get("default_circuit_type", "General"))
                    b_f = cb2.number_input("Hilos Fase", min_value=0, max_value=4, value=int(bundle.get("phase", 1)))
                    b_n = cb3.number_input("Hilos Neutro", min_value=0, max_value=2, value=int(bundle.get("neutral", 1)))
                    b_t = cb4.number_input("Hilos Tierra", min_value=0, max_value=2, value=int(bundle.get("ground", 1)))

                    save_c = st.form_submit_button("Guardar tipo de tubería", type="primary")
                    if save_c:
                        if not c_name.strip():
                            st.error("El nombre de la tubería es obligatorio.")
                        else:
                            payload_c = {
                                "id": (c_id.strip() if is_new_c and c_id.strip() else (slugify_id(c_name) if is_new_c else cur_c["id"])),
                                "name": c_name.strip(),
                                "material": c_mat.strip().upper() or "PVC",
                                "diameter": c_diam.strip() or '3/4"',
                                "layer_patterns": parse_pattern_list(c_layers),
                                "waste_pct": c_waste,
                                "default_circuit_type": c_type_desc.strip() or "General",
                                "conductors_bundle": {"phase": int(b_f), "neutral": int(b_n), "ground": int(b_t)},
                                "cost_per_m": c_cost,
                            }
                            saved_c = cm.upsert_conduit_type(payload_c)
                            st.success(f"Tubería `{saved_c['name']}` guardada.")
                            st.rerun()

                if not is_new_c:
                    if st.button("Eliminar este tipo de tubería", key=f"del_cond_{cur_c['id']}"):
                        cm.delete_conduit_type(cur_c["id"])
                        st.warning(f"Tubería `{cur_c['name']}` eliminada.")
                        st.rerun()

        # --- Subtab Parámetros Generales y JSON ---
        with cat_settings:
            with st.form("general_settings_form"):
                st.markdown("#### Parámetros de cálculo eléctrico y diseño")
                g1, g2, g3, g4 = st.columns(4)
                s_waste = g1.number_input("Desperdicio global (%)", min_value=0.0, max_value=50.0, value=float(settings.get("default_waste_pct", 10.0)), step=1.0)
                s_dv_branch = g2.number_input("Límite ΔV ramales (%)", min_value=0.5, max_value=10.0, value=float(settings.get("branch_voltage_drop_limit_pct", 3.0)), step=0.5)
                s_dv_total = g3.number_input("Límite ΔV total (%)", min_value=1.0, max_value=15.0, value=float(settings.get("total_voltage_drop_limit_pct", 5.0)), step=0.5)
                s_dv_feeder = g4.number_input("ΔV asumida alimentador (%)", min_value=0.0, max_value=5.0, value=float(settings.get("feeder_voltage_drop_pct", 1.2)), step=0.1)

                g5, g6, g7, g8 = st.columns(4)
                s_mat = g5.selectbox("Material conductor", ["Cu", "Al"], index=0 if settings.get("conductor_material", "Cu") == "Cu" else 1)
                s_pv = g6.number_input("Tensión tablero (V)", min_value=110.0, max_value=600.0, value=float(settings.get("default_panel_voltage_v", 208.0)), step=1.0)
                s_pph = g7.selectbox("Fases tablero", [1, 2, 3], index=[1, 2, 3].index(int(settings.get("default_panel_phases", 3))))
                s_max_lum = g8.number_input("Máx. salidas/circ. ilum.", min_value=1, max_value=40, value=int(settings.get("max_outlets_per_lighting_circuit", 12)))

                s_max_rec = st.number_input("Máx. salidas/circ. tomas", min_value=1, max_value=30, value=int(settings.get("max_outlets_per_receptacle_circuit", 8)))

                if st.form_submit_button("Guardar parámetros generales", type="primary"):
                    cm.update_general_settings(
                        {
                            "default_waste_pct": s_waste,
                            "branch_voltage_drop_limit_pct": s_dv_branch,
                            "total_voltage_drop_limit_pct": s_dv_total,
                            "feeder_voltage_drop_pct": s_dv_feeder,
                            "conductor_material": s_mat,
                            "default_panel_voltage_v": s_pv,
                            "default_panel_phases": int(s_pph),
                            "max_outlets_per_lighting_circuit": int(s_max_lum),
                            "max_outlets_per_receptacle_circuit": int(s_max_rec),
                        }
                    )
                    st.success("Parámetros generales actualizados.")
                    st.rerun()

            st.divider()
            st.markdown("#### Respaldo, importación y restauración de `catalog.json`")
            jc1, jc2, jc3 = st.columns(3)
            with jc1:
                st.download_button(
                    "Descargar catalog.json",
                    data=cm.export_json(),
                    file_name="catalog.json",
                    mime="application/json",
                    width="stretch",
                )
            with jc2:
                up_cat = st.file_uploader("Importar catalog.json", type=["json"], key="import_cat_json")
                if up_cat is not None and st.button("Aplicar JSON importado", width="stretch"):
                    try:
                        cm.import_json(up_cat.getvalue().decode("utf-8"))
                        st.success("Catálogo importado correctamente.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"JSON inválido: {exc}")
            with jc3:
                if st.button("Restaurar catálogo predeterminado", width="stretch"):
                    cm.reset_to_default()
                    st.success("Catálogo restaurado a valores iniciales.")
                    st.rerun()

    # ==================================================================
    # TAB 3: CÁLCULO Y DIAGRAMA DE CARGA
    # ==================================================================
    electrical_study: dict[str, Any] | None = None
    diagram_png: bytes | None = None

    with tab_calc:
        if parse_result is None:
            st.info("Carga primero un plano DXF en la barra lateral para generar el estudio eléctrico.")
        else:
            p1, p2 = st.columns(2)
            def_len = p1.number_input(
                "Longitud ramal por defecto (si no hay tablero en plano) [m]",
                min_value=1.0,
                max_value=300.0,
                value=25.0,
                step=5.0,
            )
            feeder_len = p2.number_input(
                "Longitud estimada del alimentador principal [m]",
                min_value=1.0,
                max_value=500.0,
                value=15.0,
                step=5.0,
            )

            base_study = calculate_electrical_study(
                parse_result,
                catalog,
                default_circuit_length_m=def_len,
                feeder_length_m=feeder_len,
            )

            # Permitir edición interactiva de longitud y calibre AWG por circuito
            overrides: dict[str, dict[str, Any]] = {}
            base_ckts = base_study.get("circuits", [])
            if base_ckts:
                with st.expander("Ajustar manualmente longitud (m) o calibre AWG por circuito"):
                    ov_df = pd.DataFrame(
                        [
                            {
                                "Circuito": c["circuit_id"],
                                "Carga": c["description"],
                                "Calibre AWG": c["wire_awg"],
                                "Longitud (m)": c["length_m"],
                            }
                            for c in base_ckts
                        ]
                    )
                    edited_ov = st.data_editor(
                        ov_df,
                        disabled=["Circuito", "Carga"],
                        column_config={
                            "Calibre AWG": st.column_config.SelectboxColumn("Calibre AWG", options=AWG_ORDER),
                            "Longitud (m)": st.column_config.NumberColumn("Longitud (m)", min_value=1.0, max_value=500.0, step=1.0),
                        },
                        width="stretch",
                        hide_index=True,
                        key="ckt_overrides_editor",
                    )
                    for _, row in edited_ov.iterrows():
                        overrides[str(row["Circuito"])] = {
                            "awg": str(row["Calibre AWG"]),
                            "length_m": float(row["Longitud (m)"]),
                        }

            electrical_study = calculate_electrical_study(
                parse_result,
                catalog,
                default_circuit_length_m=def_len,
                feeder_length_m=feeder_len,
                circuit_overrides=overrides,
            )

            panel = electrical_study["panel_summary"]
            alerts = electrical_study["alerts"]

            if alerts:
                st.error(f"Se detectaron {len(alerts)} alertas eléctricas:")
                for al in alerts:
                    st.markdown(f"- **{al}**")
            else:
                st.success("Todos los circuitos cumplen los límites de caída de tensión y ampacidad.")

            k1, k2, k3, k4, k5, k6 = st.columns(6)
            k1.metric("Potencia Instalada", f"{panel['installed_kw']:.2f} kW", f"{panel['installed_kva']:.2f} kVA")
            k2.metric("Potencia Demandada", f"{panel['demanded_kw']:.2f} kW", f"{panel['demanded_kva']:.2f} kVA")
            k3.metric("Corriente Total", f"{panel['total_current_a']:.1f} A")
            k4.metric("Totalizador", panel["main_breaker"], f"Acometida #{panel['main_feeder_awg']}")
            k5.metric("Espacios Tablero", f"{panel['used_poles']} polos", f"Sug. {panel['recommended_panel_spaces']} esp.")
            k6.metric("Máx. ΔV Ramal", f"{panel['max_branch_dv_pct']:.2f} %", f"Desb. fases {panel['phase_imbalance_pct']:.1f}%")

            st.markdown("#### Cuadro de Cargas por Circuito")
            dfs_calc = build_dataframes(parse_result, electrical_study)
            if dfs_calc["circuits"].empty:
                st.info("No se generaron circuitos de carga.")
            else:
                st.dataframe(
                    _style_status_df(dfs_calc["circuits"], col="Estado"),
                    width="stretch",
                    hide_index=True,
                )
                st.download_button(
                    "Descargar cuadro de cargas (CSV)",
                    data=dataframe_to_csv_bytes(dfs_calc["circuits"]),
                    file_name=f"{Path(main_name).stem}_cuadro_cargas.csv",
                    mime="text/csv",
                )

            st.markdown("#### Diagrama Visual de Carga y Balance de Fases")
            fig = generate_load_diagram(electrical_study, plan_name=main_name)
            diagram_png = figure_to_bytes(fig, fmt="png")
            diagram_svg = figure_to_bytes(fig, fmt="svg")
            plt.close(fig)

            st.image(diagram_png, width="stretch")
            d1, d2 = st.columns(2)
            d1.download_button(
                "Descargar Diagrama (PNG)",
                data=diagram_png,
                file_name=f"{Path(main_name).stem}_diagrama_cargas.png",
                mime="image/png",
                width="stretch",
            )
            d2.download_button(
                "Descargar Diagrama Vectorial (SVG)",
                data=diagram_svg,
                file_name=f"{Path(main_name).stem}_diagrama_cargas.svg",
                mime="image/svg+xml",
                width="stretch",
            )

    # ==================================================================
    # TAB 4: COMPARADOR DE PLANOS Y EXPORTAR A EXCEL
    # ==================================================================
    with tab_compare:
        st.subheader("Comparador de Planos (Plano A vs. Plano B)")
        st.caption(
            "Compara dos archivos `.dxf` (o usa el plano principal como Plano A y carga el Plano B) "
            "para detectar incrementos, reducciones y cambios de carga eléctrica."
        )

        if st.button("Generar y comparar planos de prueba (Plano A Base vs. Plano B Remodelación)"):
            pa, pb = generate_sample_plans(SAMPLES_DIR)
            st.session_state["comp_a_bytes"] = pa.read_bytes()
            st.session_state["comp_a_name"] = pa.name
            st.session_state["comp_b_bytes"] = pb.read_bytes()
            st.session_state["comp_b_name"] = pb.name
            st.success("Planos de prueba A y B cargados en el comparador.")

        ca_col, cb_col = st.columns(2)
        with ca_col:
            up_a = st.file_uploader("Plano A (Base / Referencia)", type=["dxf"], key="comp_up_a")
            use_main_as_a = st.checkbox("Usar plano principal de la barra lateral como Plano A", value=main_source is not None)
        with cb_col:
            up_b = st.file_uploader("Plano B (Nuevo / Revisado)", type=["dxf"], key="comp_up_b")

        bytes_a: bytes | None = None
        name_a = "Plano A"
        if up_a is not None:
            bytes_a = up_a.getvalue()
            name_a = up_a.name
        elif use_main_as_a and main_source is not None:
            bytes_a = main_source
            name_a = main_name
        elif "comp_a_bytes" in st.session_state:
            bytes_a = st.session_state["comp_a_bytes"]
            name_a = st.session_state.get("comp_a_name", "Plano A")

        bytes_b: bytes | None = None
        name_b = "Plano B"
        if up_b is not None:
            bytes_b = up_b.getvalue()
            name_b = up_b.name
        elif "comp_b_bytes" in st.session_state:
            bytes_b = st.session_state["comp_b_bytes"]
            name_b = st.session_state.get("comp_b_name", "Plano B")

        comparison_result: dict[str, Any] | None = None
        if bytes_a is not None and bytes_b is not None:
            try:
                parse_a = parse_dxf(
                    bytes_a,
                    catalog,
                    plan_name=name_a,
                    unit_override_factor=unit_override,
                    manual_scale_factor=manual_scale,
                    waste_pct_override=waste_override,
                    text_proximity_m=text_prox,
                    detect_standalone_text=detect_standalone_text,
                )
                study_a = calculate_electrical_study(parse_a, catalog)

                parse_b = parse_dxf(
                    bytes_b,
                    catalog,
                    plan_name=name_b,
                    unit_override_factor=unit_override,
                    manual_scale_factor=manual_scale,
                    waste_pct_override=waste_override,
                    text_proximity_m=text_prox,
                    detect_standalone_text=detect_standalone_text,
                )
                study_b = calculate_electrical_study(parse_b, catalog)

                comparison_result = compare_plans(parse_a, study_a, parse_b, study_b)
            except Exception as exc:
                st.error(f"Error al comparar planos: {exc}")

        if comparison_result:
            csum = comparison_result["summary"]
            st.markdown(f"#### Resultados: `{comparison_result['plan_a_name']}` -> `{comparison_result['plan_b_name']}`")
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Δ Salidas", f"{csum['delta_outlets']:+d}")
            m2.metric("Δ Tubería c/ holgura", f"{csum['delta_conduit_m']:+.2f} m")
            m3.metric("Δ Cableado total", f"{csum['delta_wire_m']:+.2f} m")
            m4.metric("Δ Demanda (kVA)", f"{csum['delta_demanded_kva']:+.3f} kVA")
            m5.metric("Δ Corriente Total", f"{csum['delta_current_a']:+.2f} A")

            ct1, ct2, ct3, ct4 = st.tabs(
                ["Cargas Eléctricas", "Salidas", "Accesorios", "Tuberías y Cableado"]
            )
            with ct1:
                st.dataframe(_style_status_df(pd.DataFrame(comparison_result["electrical_diff"])), width="stretch", hide_index=True)
            with ct2:
                st.dataframe(_style_status_df(pd.DataFrame(comparison_result["outlets_diff"])), width="stretch", hide_index=True)
            with ct3:
                st.dataframe(_style_status_df(pd.DataFrame(comparison_result["accessories_diff"])), width="stretch", hide_index=True)
            with ct4:
                st.dataframe(_style_status_df(pd.DataFrame(comparison_result["conduits_diff"])), width="stretch", hide_index=True)
        else:
            st.info("Carga tanto **Plano A** como **Plano B** (o usa el botón de planos de prueba) para ver la comparativa.")

        st.divider()
        st.subheader("Exportación Completa a Excel (.xlsx)")
        if parse_result is not None:
            excel_bytes = export_to_excel_bytes(
                parse_result=parse_result,
                electrical_study=electrical_study,
                comparison=comparison_result,
                diagram_png_bytes=diagram_png,
            )
            st.download_button(
                label="Descargar Reporte Completo en Excel (.xlsx)",
                data=excel_bytes,
                file_name=f"{Path(main_name).stem}_reporte_electrico.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                width="stretch",
            )
        elif comparison_result is not None:
            # Si sólo compararon A vs B sin cargar el plano principal
            excel_bytes = export_to_excel_bytes(
                parse_result=parse_b,  # type: ignore[name-defined]
                electrical_study=study_b,  # type: ignore[name-defined]
                comparison=comparison_result,
            )
            st.download_button(
                label="Descargar Comparativa en Excel (.xlsx)",
                data=excel_bytes,
                file_name="comparativa_planos_A_vs_B.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                width="stretch",
            )
        else:
            st.caption("Carga al menos un plano DXF para habilitar la exportación a Excel.")


if __name__ == "__main__":
    main()
