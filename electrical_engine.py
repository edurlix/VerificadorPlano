"""Motor de cálculo eléctrico y generación de diagramas de carga visuales.

Calcula:
- Potencia instalada y demandada (W, VA, kW, kVA).
- Corriente nominal y de diseño (1Ø, 2Ø, 3Ø).
- Caída de tensión (% y V) con alertas por límite en ramales y total.
- Dimensionamiento de breakers, calibre mínimo y espacios de tablero (polos).
- Balanceo de fases y diagrama visual de carga descargable (PNG / SVG).
"""

from __future__ import annotations

import io
import math
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt

# Tabla de propiedades aproximadas a 75°C (NEC Cap. 9 Tabla 9 & Tabla 310.16)
AWG_PROPERTIES: dict[str, dict[str, float]] = {
    "14": {"r_cu": 10.1, "r_al": 16.6, "x": 0.190, "amp_cu": 20.0, "amp_al": 15.0},
    "12": {"r_cu": 6.56, "r_al": 10.7, "x": 0.177, "amp_cu": 25.0, "amp_al": 20.0},
    "10": {"r_cu": 3.94, "r_al": 6.56, "x": 0.164, "amp_cu": 35.0, "amp_al": 30.0},
    "8": {"r_cu": 2.56, "r_al": 4.20, "x": 0.171, "amp_cu": 50.0, "amp_al": 40.0},
    "6": {"r_cu": 1.61, "r_al": 2.66, "x": 0.167, "amp_cu": 65.0, "amp_al": 50.0},
    "4": {"r_cu": 1.02, "r_al": 1.67, "x": 0.157, "amp_cu": 85.0, "amp_al": 65.0},
    "2": {"r_cu": 0.623, "r_al": 1.05, "x": 0.148, "amp_cu": 115.0, "amp_al": 90.0},
    "1/0": {"r_cu": 0.394, "r_al": 0.656, "x": 0.144, "amp_cu": 150.0, "amp_al": 120.0},
    "2/0": {"r_cu": 0.315, "r_al": 0.525, "x": 0.141, "amp_cu": 175.0, "amp_al": 135.0},
    "4/0": {"r_cu": 0.203, "r_al": 0.328, "x": 0.135, "amp_cu": 230.0, "amp_al": 180.0},
}

AWG_ORDER = ["14", "12", "10", "8", "6", "4", "2", "1/0", "2/0", "4/0"]
STANDARD_BREAKERS_A = [15, 20, 25, 30, 40, 50, 60, 70, 80, 100, 125, 150, 175, 200, 225, 250, 300, 350, 400]
COMMERCIAL_PANEL_SPACES = [8, 12, 18, 24, 30, 36, 42, 48, 60, 72]


def select_standard_breaker(design_current_a: float) -> int:
    """Selecciona el breaker comercial estándar inmediato superior a la corriente de diseño."""
    for rating in STANDARD_BREAKERS_A:
        if rating >= design_current_a:
            return rating
    return int(math.ceil(design_current_a / 50.0) * 50)


def recommend_min_awg(required_ampacity_a: float, material: str = "Cu") -> str:
    """Recomienda el calibre AWG mínimo según ampacidad a 75°C."""
    key = "amp_cu" if material.upper() == "CU" else "amp_al"
    for awg in AWG_ORDER:
        if AWG_PROPERTIES[awg][key] >= required_ampacity_a:
            return awg
    return "4/0"


def compute_power_components(
    power_value: float, power_unit: str, power_factor: float
) -> tuple[float, float]:
    """Convierte potencia nominal a tupla `(P_watts, S_va)`."""
    pf = min(1.0, max(0.1, float(power_factor)))
    val = max(0.0, float(power_value))
    if str(power_unit).upper() == "VA":
        s_va = val
        p_w = val * pf
    else:
        p_w = val
        s_va = val / pf
    return p_w, s_va


def compute_current_a(s_va: float, voltage_v: float, phases: int) -> float:
    """Calcula corriente en amperios para sistema 1Ø, 2Ø o 3Ø."""
    v = max(1.0, float(voltage_v))
    if phases == 3:
        return s_va / (math.sqrt(3.0) * v)
    return s_va / v


def compute_voltage_drop(
    *,
    current_a: float,
    length_m: float,
    voltage_v: float,
    phases: int,
    power_factor: float,
    awg: str = "12",
    conductor_material: str = "Cu",
) -> tuple[float, float]:
    """Calcula caída de tensión `(delta_v_volts, delta_v_pct)`."""
    props = AWG_PROPERTIES.get(str(awg), AWG_PROPERTIES["12"])
    r_ohm_km = props["r_cu"] if conductor_material.upper() == "CU" else props["r_al"]
    x_ohm_km = props["x"]

    pf = min(1.0, max(0.1, float(power_factor)))
    sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
    z_eff = r_ohm_km * pf + x_ohm_km * sin_phi

    k_factor = math.sqrt(3.0) if phases == 3 else 2.0
    delta_v = (k_factor * max(0.0, length_m) * max(0.0, current_a) * z_eff) / 1000.0
    delta_v_pct = (delta_v / max(1.0, voltage_v)) * 100.0
    return delta_v, delta_v_pct


def _estimate_circuit_length_m(
    instances: list[dict[str, Any]],
    panel_coords: list[tuple[float, float]],
    fallback_length_m: float,
) -> float:
    """Estima la longitud de ida del circuito desde el tablero detectado hasta la carga más lejana."""
    if not instances or not panel_coords:
        return fallback_length_m

    max_dist = 0.0
    for inst in instances:
        ix, iy = inst.get("x_m", 0.0), inst.get("y_m", 0.0)
        nearest_panel_dist = min(
            abs(ix - px) + abs(iy - py)  # distancia Manhattan aproximando canalización ortogonal
            for px, py in panel_coords
        )
        if nearest_panel_dist > max_dist:
            max_dist = nearest_panel_dist

    if max_dist < 1.0:
        return fallback_length_m
    return round(max_dist * 1.15 + 3.0, 1)  # +15% curvas y +3m subidas


def calculate_electrical_study(
    parse_result: dict[str, Any],
    catalog: dict[str, Any],
    *,
    default_circuit_length_m: float = 25.0,
    feeder_length_m: float = 15.0,
    circuit_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Ejecuta el estudio eléctrico completo a partir del parseo DXF y del catálogo."""
    settings = catalog.get("general_settings", {})
    branch_limit_pct = float(settings.get("branch_voltage_drop_limit_pct", 3.0))
    total_limit_pct = float(settings.get("total_voltage_drop_limit_pct", 5.0))
    feeder_dv_pct = float(settings.get("feeder_voltage_drop_pct", 1.2))
    material = str(settings.get("conductor_material", "Cu")).upper()
    panel_v = float(settings.get("default_panel_voltage_v", 208.0))
    panel_phases = int(settings.get("default_panel_phases", 3))
    max_lighting = max(1, int(settings.get("max_outlets_per_lighting_circuit", 12)))
    max_receptacles = max(1, int(settings.get("max_outlets_per_receptacle_circuit", 8)))

    outlet_by_id = {o["id"]: o for o in catalog.get("outlet_types", [])}
    instances = parse_result.get("outlet_instances", [])
    circuit_overrides = circuit_overrides or {}

    # Localizar tableros detectados para estimar distancias reales en planta
    panel_coords = [
        (inst["x_m"], inst["y_m"])
        for inst in instances
        if outlet_by_id.get(inst["outlet_id"], {}).get("category", "").lower() == "tableros"
        or "tablero" in inst["outlet_id"].lower()
    ]

    # Agrupar instancias por tipo de salida (y subdividir en circuitos ramales realistas)
    instances_by_outlet: dict[str, list[dict[str, Any]]] = {}
    for inst in instances:
        oid = inst["outlet_id"]
        instances_by_outlet.setdefault(oid, []).append(inst)

    circuits: list[dict[str, Any]] = []
    outlet_loads: list[dict[str, Any]] = []
    circuit_counter = 1

    for out in parse_result.get("outlets", []):
        oid = out["outlet_id"]
        count = int(out["count"])
        odefs = outlet_by_id.get(oid)
        if not odefs or count <= 0:
            continue

        elec = odefs.get("electrical", {})
        p_unit_w, s_unit_va = compute_power_components(
            elec.get("power_value", 0.0),
            elec.get("power_unit", "W"),
            elec.get("power_factor", 0.9),
        )
        if s_unit_va <= 0.0:
            # Equipos sin carga propia (ej. Tableros) no generan circuito ramal de consumo
            continue

        pf = float(elec.get("power_factor", 0.9))
        voltage_v = float(elec.get("voltage_v", 120.0))
        phases = int(elec.get("phases", 1))
        demand_factor = float(elec.get("demand_factor", 1.0))
        continuous = bool(elec.get("continuous_load", False))
        awg = str(elec.get("wire_gauge_awg", "12"))
        category = odefs.get("category", "General")

        p_inst_total_w = p_unit_w * count
        s_inst_total_va = s_unit_va * count
        p_dem_total_w = p_inst_total_w * demand_factor
        s_dem_total_va = s_inst_total_va * demand_factor
        i_dem_total_a = compute_current_a(s_dem_total_va, voltage_v, phases)

        outlet_loads.append(
            {
                "outlet_id": oid,
                "name": odefs["name"],
                "category": category,
                "count": count,
                "unit_power": f"{elec.get('power_value', 0)} {elec.get('power_unit', 'W')}",
                "voltage_v": voltage_v,
                "phases": phases,
                "power_factor": pf,
                "demand_factor": demand_factor,
                "installed_kw": round(p_inst_total_w / 1000.0, 3),
                "installed_kva": round(s_inst_total_va / 1000.0, 3),
                "demanded_kw": round(p_dem_total_w / 1000.0, 3),
                "demanded_kva": round(s_dem_total_va / 1000.0, 3),
                "demanded_current_a": round(i_dem_total_a, 2),
            }
        )

        # Subdivisión en circuitos ramales
        oid_instances = instances_by_outlet.get(oid, [])
        has_explicit_tags = any(inst.get("circuit_tag") for inst in oid_instances)

        groups: list[tuple[str | None, list[dict[str, Any]]]] = []
        if has_explicit_tags:
            tagged: dict[str, list[dict[str, Any]]] = {}
            for inst in oid_instances:
                tag = inst.get("circuit_tag") or "SIN-TAG"
                tagged.setdefault(tag, []).append(inst)
            for tag, grp in sorted(tagged.items()):
                groups.append((tag if tag != "SIN-TAG" else None, grp))
        else:
            if phases > 1 or s_unit_va >= 1200.0:
                max_per_ckt = 1
            elif "ilum" in category.lower() or "ilum" in oid.lower():
                max_per_ckt = max_lighting
            else:
                max_per_ckt = max_receptacles

            for start in range(0, len(oid_instances), max_per_ckt):
                groups.append((None, oid_instances[start : start + max_per_ckt]))

        if not groups:
            groups = [(None, [{}] * count)]

        for tag_label, grp_instances in groups:
            n_out = len(grp_instances)
            cid = f"C-{circuit_counter:02d}"
            circuit_counter += 1

            ov = circuit_overrides.get(cid, {})
            ckt_awg = str(ov.get("awg", awg))
            ckt_len = float(
                ov.get(
                    "length_m",
                    _estimate_circuit_length_m(grp_instances, panel_coords, default_circuit_length_m),
                )
            )

            ckt_p_inst_w = p_unit_w * n_out
            ckt_s_inst_va = s_unit_va * n_out
            ckt_p_dem_w = ckt_p_inst_w * demand_factor
            ckt_s_dem_va = ckt_s_inst_va * demand_factor
            ckt_i_dem_a = compute_current_a(ckt_s_dem_va, voltage_v, phases)
            ckt_i_design_a = ckt_i_dem_a * (1.25 if continuous else 1.0)
            breaker_a = select_standard_breaker(max(ckt_i_design_a, 10.0))

            dv_v, dv_branch_pct = compute_voltage_drop(
                current_a=ckt_i_dem_a,
                length_m=ckt_len,
                voltage_v=voltage_v,
                phases=phases,
                power_factor=pf,
                awg=ckt_awg,
                conductor_material=material,
            )
            dv_total_pct = dv_branch_pct + feeder_dv_pct

            wire_props = AWG_PROPERTIES.get(ckt_awg, AWG_PROPERTIES["12"])
            wire_amp = wire_props["amp_cu"] if material == "CU" else wire_props["amp_al"]
            rec_awg = recommend_min_awg(max(ckt_i_design_a, float(breaker_a) * 0.8), material)
            ampacity_alert = ckt_i_design_a > wire_amp
            branch_alert = dv_branch_pct > branch_limit_pct
            total_alert = dv_total_pct > total_limit_pct

            circuits.append(
                {
                    "circuit_id": cid,
                    "tag": tag_label or cid,
                    "outlet_id": oid,
                    "description": f"{odefs['name']} ({n_out} und)",
                    "category": category,
                    "outlets_count": n_out,
                    "phases": phases,
                    "voltage_v": voltage_v,
                    "power_factor": pf,
                    "installed_kw": round(ckt_p_inst_w / 1000.0, 3),
                    "installed_kva": round(ckt_s_inst_va / 1000.0, 3),
                    "demanded_kw": round(ckt_p_dem_w / 1000.0, 3),
                    "demanded_kva": round(ckt_s_dem_va / 1000.0, 3),
                    "current_a": round(ckt_i_dem_a, 2),
                    "design_current_a": round(ckt_i_design_a, 2),
                    "breaker": f"{phases}x{breaker_a}A",
                    "breaker_a": breaker_a,
                    "poles": phases,
                    "wire_awg": ckt_awg,
                    "wire_ampacity_a": wire_amp,
                    "recommended_awg": rec_awg,
                    "length_m": round(ckt_len, 1),
                    "voltage_drop_v": round(dv_v, 2),
                    "voltage_drop_pct": round(dv_branch_pct, 2),
                    "total_voltage_drop_pct": round(dv_total_pct, 2),
                    "branch_alert": branch_alert,
                    "total_alert": total_alert,
                    "ampacity_alert": ampacity_alert,
                    "status": (
                        "ALERTA"
                        if (branch_alert or total_alert or ampacity_alert)
                        else "OK"
                    ),
                    "assigned_phases": "",  # se llena en balanceo
                }
            )

    # Balanceo greedy de fases (R / S / T)
    phase_kva = {"R (L1)": 0.0, "S (L2)": 0.0, "T (L3)": 0.0}
    phase_keys = ["R (L1)", "S (L2)", "T (L3)"]
    # Ordenar mayor a menor carga para un mejor balanceo
    for ckt in sorted(circuits, key=lambda c: -c["demanded_kva"]):
        p = ckt["phases"]
        kva = ckt["demanded_kva"]
        if p == 3:
            for pk in phase_keys:
                phase_kva[pk] += kva / 3.0
            ckt["assigned_phases"] = "R-S-T"
        elif p == 2:
            # Asignar a las 2 fases menos cargadas
            least_two = sorted(phase_keys, key=lambda pk: phase_kva[pk])[:2]
            for pk in least_two:
                phase_kva[pk] += kva / 2.0
            ckt["assigned_phases"] = "-".join(k[0] for k in least_two)
        else:
            least_one = min(phase_keys, key=lambda pk: phase_kva[pk])
            phase_kva[least_one] += kva
            ckt["assigned_phases"] = least_one[0]

    # Totales generales y dimensionamiento de tablero principal
    total_inst_kw = sum(c["installed_kw"] for c in circuits)
    total_inst_kva = sum(c["installed_kva"] for c in circuits)
    total_dem_kw = sum(c["demanded_kw"] for c in circuits)
    total_dem_kva = sum(c["demanded_kva"] for c in circuits)

    total_panel_current_a = compute_current_a(total_dem_kva * 1000.0, panel_v, panel_phases)
    main_design_a = total_panel_current_a * 1.15
    main_breaker_a = select_standard_breaker(max(main_design_a, 30.0)) if circuits else 30

    used_poles = sum(c["poles"] for c in circuits)
    spare_poles_target = math.ceil(used_poles * 1.2)
    recommended_panel_spaces = next(
        (sp for sp in COMMERCIAL_PANEL_SPACES if sp >= spare_poles_target),
        max(72, spare_poles_target),
    )

    max_phase = max(phase_kva.values()) if phase_kva else 0.0
    min_phase = min(phase_kva.values()) if phase_kva else 0.0
    avg_phase = (sum(phase_kva.values()) / 3.0) if phase_kva else 0.0
    imbalance_pct = ((max_phase - min_phase) / avg_phase * 100.0) if avg_phase > 0 else 0.0

    # Alimentador principal sugerido
    main_feeder_awg = recommend_min_awg(main_breaker_a, material)
    feeder_dv_v, feeder_calc_dv_pct = compute_voltage_drop(
        current_a=total_panel_current_a,
        length_m=feeder_length_m,
        voltage_v=panel_v,
        phases=panel_phases,
        power_factor=(total_dem_kw / total_dem_kva) if total_dem_kva > 0 else 0.9,
        awg=main_feeder_awg,
        conductor_material=material,
    )

    alerts_list: list[str] = []
    for c in circuits:
        if c["branch_alert"]:
            alerts_list.append(
                f"{c['circuit_id']} ({c['description']}): caída en ramal {c['voltage_drop_pct']:.2f}% > {branch_limit_pct:.1f}%."
            )
        if c["total_alert"]:
            alerts_list.append(
                f"{c['circuit_id']} ({c['description']}): caída total {c['total_voltage_drop_pct']:.2f}% > {total_limit_pct:.1f}%."
            )
        if c["ampacity_alert"]:
            alerts_list.append(
                f"{c['circuit_id']} ({c['description']}): corriente {c['design_current_a']:.1f}A supera ampacidad AWG {c['wire_awg']} ({c['wire_ampacity_a']}A). Sugerido: AWG {c['recommended_awg']}."
            )

    return {
        "settings": {
            "branch_voltage_drop_limit_pct": branch_limit_pct,
            "total_voltage_drop_limit_pct": total_limit_pct,
            "feeder_voltage_drop_pct": feeder_dv_pct,
            "conductor_material": material,
            "panel_voltage_v": panel_v,
            "panel_phases": panel_phases,
        },
        "panel_summary": {
            "total_circuits": len(circuits),
            "installed_kw": round(total_inst_kw, 3),
            "installed_kva": round(total_inst_kva, 3),
            "demanded_kw": round(total_dem_kw, 3),
            "demanded_kva": round(total_dem_kva, 3),
            "global_power_factor": round((total_dem_kw / total_dem_kva), 3) if total_dem_kva > 0 else 1.0,
            "total_current_a": round(total_panel_current_a, 2),
            "main_breaker": f"{panel_phases}x{main_breaker_a}A",
            "main_breaker_a": main_breaker_a,
            "main_feeder_awg": main_feeder_awg,
            "feeder_calc_dv_v": round(feeder_dv_v, 2),
            "feeder_calc_dv_pct": round(feeder_calc_dv_pct, 2),
            "used_poles": used_poles,
            "recommended_panel_spaces": recommended_panel_spaces,
            "max_branch_dv_pct": round(max((c["voltage_drop_pct"] for c in circuits), default=0.0), 2),
            "max_total_dv_pct": round(max((c["total_voltage_drop_pct"] for c in circuits), default=0.0), 2),
            "phase_balance_kva": {k: round(v, 3) for k, v in phase_kva.items()},
            "phase_imbalance_pct": round(imbalance_pct, 1),
            "alerts_count": len(alerts_list),
        },
        "outlet_loads": outlet_loads,
        "circuits": circuits,
        "alerts": alerts_list,
    }


def generate_load_diagram(
    study: dict[str, Any],
    plan_name: str = "Plano Eléctrico",
) -> plt.Figure:
    """Genera un diagrama visual completo (Unifilar de cargas + Balance de fases + Caída de tensión)."""
    circuits = study.get("circuits", [])
    panel = study.get("panel_summary", {})
    settings = study.get("settings", {})
    branch_limit = float(settings.get("branch_voltage_drop_limit_pct", 3.0))

    n_ckts = max(1, len(circuits))
    fig_height = max(7.5, 4.6 + min(n_ckts, 16) * 0.25)
    fig = plt.figure(figsize=(14, fig_height), dpi=150)
    fig.patch.set_facecolor("#F8FAFC")

    gs = fig.add_gridspec(2, 2, height_ratios=[1.35, 1.0], width_ratios=[1.15, 1.0], hspace=0.34, wspace=0.25)

    # ------------------------------------------------------------------
    # Panel superior (colspan=2): Diagrama Unifilar de Tablero y Ramales
    # ------------------------------------------------------------------
    ax_tree = fig.add_subplot(gs[0, :])
    ax_tree.set_facecolor("#FFFFFF")
    ax_tree.axis("off")

    ax_tree.set_title(
        f"DIAGRAMA DE CARGA Y CUADRO UNIFILAR — {plan_name.upper()}",
        fontsize=13,
        fontweight="bold",
        color="#0F172A",
        pad=12,
    )

    if not circuits:
        ax_tree.text(
            0.5,
            0.5,
            "No hay circuitos de carga detectados para graficar.",
            ha="center",
            va="center",
            fontsize=12,
            color="#64748B",
        )
    else:
        shown_circuits = circuits[:14]  # hasta 14 ramales visibles limpiamente en el unifilar
        ax_tree.set_xlim(0, 100)
        ax_tree.set_ylim(0, 100)

        # Caja de acometida / tablero principal
        panel_box = patches.FancyBboxPatch(
            (31, 78),
            38,
            18,
            boxstyle="round,pad=0.8,rounding_size=2",
            linewidth=1.8,
            edgecolor="#1E3A8A",
            facecolor="#EFF6FF",
        )
        ax_tree.add_patch(panel_box)
        ax_tree.text(
            50,
            90.5,
            f"TABLERO PRINCIPAL ({panel.get('recommended_panel_spaces', 24)} Espacios | {int(settings.get('panel_voltage_v', 208))}V - {int(settings.get('panel_phases', 3))}Ø)",
            ha="center",
            va="center",
            fontsize=9.5,
            fontweight="bold",
            color="#1E3A8A",
        )
        ax_tree.text(
            50,
            84.5,
            f"Totalizador: {panel.get('main_breaker', '3x100A')} | AWG {panel.get('main_feeder_awg', '4')} | Dem: {panel.get('demanded_kva', 0):.2f} kVA ({panel.get('total_current_a', 0):.1f} A)",
            ha="center",
            va="center",
            fontsize=8.5,
            color="#1E293B",
        )

        # Barra colectora (Busbar)
        ax_tree.plot([50, 50], [78, 69], color="#1E3A8A", lw=2.2)
        left_x = 6.0
        right_x = 94.0
        ax_tree.plot([left_x, right_x], [69, 69], color="#0F172A", lw=3.0)

        count_s = len(shown_circuits)
        xs = [50.0] if count_s == 1 else [left_x + i * (right_x - left_x) / (count_s - 1) for i in range(count_s)]
        box_w = min(11.5, (right_x - left_x) / max(1, count_s) * 0.86)

        for x, ckt in zip(xs, shown_circuits):
            # Bajada desde barra hacia breaker + carga
            ax_tree.plot([x, x], [69, 58], color="#475569", lw=1.4)
            # Símbolo breaker
            brk_circle = patches.Circle((x, 63.5), radius=1.2, facecolor="#FFFFFF", edgecolor="#0F172A", lw=1.2)
            ax_tree.add_patch(brk_circle)
            ax_tree.text(x, 59.5, ckt["breaker"], ha="center", va="bottom", fontsize=7.0, fontweight="bold", color="#0F172A")

            is_alert = ckt["status"] == "ALERTA"
            edge_col = "#DC2626" if is_alert else "#059669"
            fill_col = "#FEF2F2" if is_alert else "#ECFDF5"

            card = patches.FancyBboxPatch(
                (x - box_w / 2, 12),
                box_w,
                44,
                boxstyle="round,pad=0.4,rounding_size=1.2",
                linewidth=1.3,
                edgecolor=edge_col,
                facecolor=fill_col,
            )
            ax_tree.add_patch(card)

            short_desc = ckt["description"][:16] + ("…" if len(ckt["description"]) > 16 else "")
            ax_tree.text(x, 51.5, ckt["circuit_id"], ha="center", va="center", fontsize=8.0, fontweight="bold", color="#0F172A")
            ax_tree.text(x, 43.0, short_desc, ha="center", va="center", fontsize=6.4, color="#334155")
            ax_tree.text(x, 34.5, f"{ckt['demanded_kva']:.2f} kVA", ha="center", va="center", fontsize=7.0, fontweight="bold", color="#1E293B")
            ax_tree.text(x, 28.0, f"{ckt['current_a']:.1f} A | #{ckt['wire_awg']}", ha="center", va="center", fontsize=6.5, color="#334155")
            ax_tree.text(
                x,
                19.5,
                f"ΔV {ckt['voltage_drop_pct']:.2f}%",
                ha="center",
                va="center",
                fontsize=7.0,
                fontweight="bold",
                color=edge_col,
            )
            ax_tree.text(x, 14.0, f"Fase {ckt['assigned_phases']}", ha="center", va="center", fontsize=6.2, color="#475569")

        if len(circuits) > len(shown_circuits):
            ax_tree.text(
                50,
                4,
                f"Nota: Se muestran los primeros {len(shown_circuits)} circuitos de {len(circuits)} totales en el esquema unifilar.",
                ha="center",
                va="center",
                fontsize=8.0,
                style="italic",
                color="#64748B",
            )

    # ------------------------------------------------------------------
    # Panel inferior izquierdo: Caída de tensión por circuito
    # ------------------------------------------------------------------
    ax_dv = fig.add_subplot(gs[1, 0])
    ax_dv.set_facecolor("#FFFFFF")
    if circuits:
        labels = [c["circuit_id"] for c in circuits[:18]]
        dvs = [c["voltage_drop_pct"] for c in circuits[:18]]
        colors = ["#EF4444" if v > branch_limit else "#10B981" for v in dvs]
        bars = ax_dv.barh(labels[::-1], dvs[::-1], color=colors[::-1], height=0.62, edgecolor="#334155", linewidth=0.5)
        ax_dv.axvline(branch_limit, color="#DC2626", linestyle="--", linewidth=1.4, label=f"Límite ramal ({branch_limit:.1f}%)")
        for bar in bars:
            w = bar.get_width()
            ax_dv.text(w + 0.06, bar.get_y() + bar.get_height() / 2, f"{w:.2f}%", va="center", fontsize=7.5, color="#0F172A")
        ax_dv.set_xlim(0, max(branch_limit * 1.35, max(dvs, default=1.0) * 1.25))
        ax_dv.legend(loc="lower right", fontsize=8)
    ax_dv.set_title("Caída de Tensión por Circuito (%)", fontsize=10.5, fontweight="bold", color="#0F172A")
    ax_dv.set_xlabel("ΔV (%)", fontsize=9)
    ax_dv.grid(axis="x", linestyle=":", alpha=0.5)

    # ------------------------------------------------------------------
    # Panel inferior derecho: Balance de Fases (kVA)
    # ------------------------------------------------------------------
    ax_ph = fig.add_subplot(gs[1, 1])
    ax_ph.set_facecolor("#FFFFFF")
    phase_bal = panel.get("phase_balance_kva", {"R (L1)": 0.0, "S (L2)": 0.0, "T (L3)": 0.0})
    ph_names = list(phase_bal.keys())
    ph_vals = list(phase_bal.values())
    ph_colors = ["#2563EB", "#D97706", "#7C3AED"]
    bars_ph = ax_ph.bar(ph_names, ph_vals, color=ph_colors[: len(ph_names)], width=0.5, edgecolor="#1E293B", linewidth=0.6)
    for bar in bars_ph:
        h = bar.get_height()
        ax_ph.text(bar.get_x() + bar.get_width() / 2, h + max(ph_vals, default=1.0) * 0.02, f"{h:.2f} kVA", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#0F172A")
    ax_ph.set_ylim(0, max(ph_vals, default=1.0) * 1.25 + 0.1)
    ax_ph.set_title(f"Balance de Cargas por Fase (Desbalance: {panel.get('phase_imbalance_pct', 0):.1f}%)", fontsize=10.5, fontweight="bold", color="#0F172A")
    ax_ph.set_ylabel("Potencia Demandada (kVA)", fontsize=9)
    ax_ph.grid(axis="y", linestyle=":", alpha=0.5)

    return fig


def figure_to_bytes(fig: plt.Figure, fmt: str = "png") -> bytes:
    """Convierte una figura matplotlib a bytes PNG o SVG descargables."""
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, bbox_inches="tight", dpi=150)
    buf.seek(0)
    return buf.getvalue()
