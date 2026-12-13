"""Generador de planos DXF sintéticos de prueba para validar la aplicación.

Crea dos planos realistas de una oficina (`Plano A - Base` y `Plano B - Remodelación`)
con luminarias, tomacorrientes normales, tomacorrientes regulados/UPS, cajas de piso,
aires acondicionados, tablero eléctrico y tramos de tubería PVC, EMT e IMC usando
entidades LINE, LWPOLYLINE (con curvas/bulges), ARC y SPLINE.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import ezdxf


SAMPLES_DIR = Path(__file__).resolve().parent / "samples"


def _ensure_block(doc: ezdxf.document.Drawing, name: str, shape: str, color: int) -> None:
    if name in doc.blocks:
        return
    blk = doc.blocks.new(name=name)
    if shape == "luminaire":
        blk.add_lwpolyline([(-0.3, -0.3), (0.3, -0.3), (0.3, 0.3), (-0.3, 0.3)], close=True, dxfattribs={"color": color})
        blk.add_line((-0.3, -0.3), (0.3, 0.3), dxfattribs={"color": color})
        blk.add_line((-0.3, 0.3), (0.3, -0.3), dxfattribs={"color": color})
    elif shape == "outlet":
        blk.add_circle((0, 0), radius=0.18, dxfattribs={"color": color})
        blk.add_line((-0.18, 0), (0.18, 0), dxfattribs={"color": color})
    elif shape == "ups":
        blk.add_circle((0, 0), radius=0.20, dxfattribs={"color": color})
        blk.add_lwpolyline([(-0.14, -0.14), (0.14, -0.14), (0.14, 0.14), (-0.14, 0.14)], close=True, dxfattribs={"color": color})
    elif shape == "floor_box":
        blk.add_lwpolyline([(-0.22, -0.16), (0.22, -0.16), (0.22, 0.16), (-0.22, 0.16)], close=True, dxfattribs={"color": color})
        blk.add_circle((0, 0), radius=0.08, dxfattribs={"color": color})
    elif shape == "ac":
        blk.add_lwpolyline([(-0.45, -0.22), (0.45, -0.22), (0.45, 0.22), (-0.45, 0.22)], close=True, dxfattribs={"color": color})
        blk.add_text("AC", height=0.18, dxfattribs={"color": color}).set_placement((-0.16, -0.08))
    elif shape == "panel":
        blk.add_lwpolyline([(-0.35, -0.25), (0.35, -0.25), (0.35, 0.25), (-0.35, 0.25)], close=True, dxfattribs={"color": color})
        blk.add_solid([(-0.35, -0.25), (0.35, 0.25), (-0.35, 0.25)], dxfattribs={"color": color})
    blk.add_attdef("CIRCUITO", insert=(0.25, 0.25), dxfattribs={"height": 0.14, "color": color})


def _setup_layers(doc: ezdxf.document.Drawing) -> None:
    layers = [
        ("A-WALL", 7),
        ("E-TABLERO", 1),
        ("E-ILUM-OFICINA", 2),
        ("E-TOMA-NORM", 3),
        ("E-TOMA-UPS", 30),
        ("E-CAJA-PISO", 4),
        ("E-AC-FUERZA", 6),
        ("E-TUB-EMT-34", 2),
        ("E-TUB-PVC-34", 3),
        ("E-TUB-IMC-1", 6),
        ("E-TEXTOS", 7),
    ]
    for name, color in layers:
        if name not in doc.layers:
            doc.layers.add(name=name, color=color)


def _place_block_with_tag(
    msp: ezdxf.layouts.Modelspace,
    block_name: str,
    pos: tuple[float, float],
    layer: str,
    circuit_tag: str | None = None,
) -> None:
    ins = msp.add_blockref(block_name, pos, dxfattribs={"layer": layer})
    if circuit_tag:
        ins.add_auto_attribs({"CIRCUITO": circuit_tag})


def _build_office_plan(
    *,
    variant: str,
    output_path: Path,
) -> Path:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6  # Metros
    _setup_layers(doc)

    _ensure_block(doc, "TABLERO_GEN", "panel", 1)
    _ensure_block(doc, "LUM_PANEL_60X60", "luminaire", 2)
    _ensure_block(doc, "TOMA_NORM_DOBLE", "outlet", 3)
    _ensure_block(doc, "TOMA_UPS_REG", "ups", 30)
    _ensure_block(doc, "CAJA_PISO_2C", "floor_box", 4)
    _ensure_block(doc, "AC_MINISPLIT_24K", "ac", 6)

    msp = doc.modelspace()

    # Muros arquitectónicos (capa no eléctrica A-WALL para demostrar separación en el Inspector)
    msp.add_lwpolyline([(0, 0), (18, 0), (18, 12), (0, 12)], close=True, dxfattribs={"layer": "A-WALL"})
    msp.add_line((9, 0), (9, 8), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 8), (18, 8), dxfattribs={"layer": "A-WALL"})

    # Tablero principal
    _place_block_with_tag(msp, "TABLERO_GEN", (0.8, 6.0), "E-TABLERO")
    msp.add_text("TD-GENERAL 208V 3F", height=0.28, dxfattribs={"layer": "E-TEXTOS"}).set_placement((1.2, 6.4))

    # Luminarias
    lum_coords: list[tuple[float, float]] = [
        (3.0, 2.0), (6.0, 2.0), (3.0, 5.5), (6.0, 5.5),
        (12.0, 2.0), (15.0, 2.0), (12.0, 5.5), (15.0, 5.5),
        (3.0, 10.0), (7.0, 10.0), (11.0, 10.0), (15.0, 10.0),
    ]
    if variant == "B":
        # Ampliación: 4 luminarias adicionales en pasillo y sala
        lum_coords.extend([(4.5, 3.8), (13.5, 3.8), (9.0, 10.0), (16.5, 10.0)])

    for idx, pos in enumerate(lum_coords):
        tag = "C1" if idx < 8 else "C2"
        _place_block_with_tag(msp, "LUM_PANEL_60X60", pos, "E-ILUM-OFICINA", tag)

    # Tomacorrientes normales
    toma_norm_coords: list[tuple[float, float]] = [
        (2.0, 0.3), (5.0, 0.3), (8.5, 2.5), (8.5, 5.5),
        (10.5, 0.3), (14.0, 0.3), (17.7, 3.0), (17.7, 6.0),
        (2.5, 11.7), (14.5, 11.7),
    ]
    if variant == "B":
        # En remodelación se reemplazan 2 tomas normales por regulados y se agregan en otro muro
        toma_norm_coords = toma_norm_coords[:-2] + [(5.5, 11.7)]

    for idx, pos in enumerate(toma_norm_coords):
        tag = "C3" if idx < 6 else "C4"
        _place_block_with_tag(msp, "TOMA_NORM_DOBLE", pos, "E-TOMA-NORM", tag)

    # Tomacorrientes regulados / UPS
    ups_coords: list[tuple[float, float]] = [
        (2.0, 4.0), (5.0, 4.0), (11.0, 4.0), (14.0, 4.0), (4.0, 8.4), (12.0, 8.4)
    ]
    if variant == "B":
        ups_coords.extend([(7.0, 8.4), (15.5, 8.4), (2.5, 11.7), (14.5, 11.7)])

    for idx, pos in enumerate(ups_coords):
        tag = "C5" if idx < 6 else "C6"
        _place_block_with_tag(msp, "TOMA_UPS_REG", pos, "E-TOMA-UPS", tag)

    # Cajas de piso
    floor_coords: list[tuple[float, float]] = [(4.5, 10.0), (13.5, 10.0), (13.5, 4.5)]
    if variant == "B":
        floor_coords.extend([(4.5, 4.5), (9.0, 10.2)])

    for pos in floor_coords:
        _place_block_with_tag(msp, "CAJA_PISO_2C", pos, "E-CAJA-PISO", "C7")

    # Aires acondicionados
    ac_coords: list[tuple[float, float]] = [(17.2, 1.5), (17.2, 10.5)]
    if variant == "B":
        ac_coords.append((8.4, 11.2))

    for idx, pos in enumerate(ac_coords):
        _place_block_with_tag(msp, "AC_MINISPLIT_24K", pos, "E-AC-FUERZA", f"C{8 + idx}")

    # ------------------------------------------------------------------
    # Tuberías con distintas entidades geométricas (LINE, LWPOLYLINE, ARC, SPLINE)
    # ------------------------------------------------------------------
    # 1. Tubería EMT 3/4" (Iluminación)
    msp.add_lwpolyline([(0.8, 6.0), (3.0, 5.5), (6.0, 5.5), (12.0, 5.5), (15.0, 5.5)], dxfattribs={"layer": "E-TUB-EMT-34"})
    msp.add_lwpolyline([(3.0, 5.5), (3.0, 2.0), (6.0, 2.0)], dxfattribs={"layer": "E-TUB-EMT-34"})
    msp.add_lwpolyline([(12.0, 5.5), (12.0, 2.0), (15.0, 2.0)], dxfattribs={"layer": "E-TUB-EMT-34"})
    msp.add_lwpolyline([(0.8, 6.0), (0.8, 10.0), (3.0, 10.0), (7.0, 10.0), (11.0, 10.0), (15.0, 10.0)], dxfattribs={"layer": "E-TUB-EMT-34"})
    # Arco de transición EMT
    msp.add_arc(center=(3.0, 5.5), radius=0.8, start_angle=0, end_angle=90, dxfattribs={"layer": "E-TUB-EMT-34"})
    if variant == "B":
        msp.add_line((4.5, 5.5), (4.5, 3.8), dxfattribs={"layer": "E-TUB-EMT-34"})
        msp.add_line((13.5, 5.5), (13.5, 3.8), dxfattribs={"layer": "E-TUB-EMT-34"})
        msp.add_line((15.0, 10.0), (16.5, 10.0), dxfattribs={"layer": "E-TUB-EMT-34"})

    # 2. Tubería PVC 3/4" (Tomacorrientes y cajas de piso)
    msp.add_lwpolyline([(0.8, 6.0), (0.8, 0.3), (5.0, 0.3), (10.5, 0.3), (14.0, 0.3), (17.7, 0.3), (17.7, 6.0)], dxfattribs={"layer": "E-TUB-PVC-34"})
    msp.add_lwpolyline([(0.8, 6.0), (2.0, 4.0), (5.0, 4.0), (11.0, 4.0), (14.0, 4.0)], dxfattribs={"layer": "E-TUB-PVC-34"})
    # Polilínea con bulge (curva en esquina) hacia cajas de piso
    msp.add_lwpolyline([(0.8, 6.0, 0, 0, 0.4), (4.5, 8.4, 0, 0, 0), (4.5, 10.0, 0, 0, 0), (13.5, 10.0, 0, 0, 0)], format="xyseb", dxfattribs={"layer": "E-TUB-PVC-34"})
    # Spline de derivación hacia caja de piso sur
    msp.add_spline([(11.0, 4.0), (12.2, 4.2), (13.5, 4.5)], dxfattribs={"layer": "E-TUB-PVC-34"})
    if variant == "B":
        msp.add_lwpolyline([(4.5, 8.4), (15.5, 8.4)], dxfattribs={"layer": "E-TUB-PVC-34"})
        msp.add_line((4.5, 4.0), (4.5, 4.5), dxfattribs={"layer": "E-TUB-PVC-34"})

    # 3. Tubería IMC 1" (Fuerza A/C y acometidas)
    msp.add_lwpolyline([(0.8, 6.0), (0.8, 7.6), (17.2, 7.6), (17.2, 1.5)], dxfattribs={"layer": "E-TUB-IMC-1"})
    msp.add_line((17.2, 7.6), (17.2, 10.5), dxfattribs={"layer": "E-TUB-IMC-1"})
    if variant == "B":
        msp.add_lwpolyline([(0.8, 7.6), (8.4, 7.6), (8.4, 11.2)], dxfattribs={"layer": "E-TUB-IMC-1"})

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(output_path))
    return output_path


def generate_sample_plans(output_dir: str | Path | None = None) -> tuple[Path, Path]:
    """Genera ambos planos DXF de prueba (Plano A y Plano B) y devuelve sus rutas."""
    target_dir = Path(output_dir) if output_dir else SAMPLES_DIR
    path_a = _build_office_plan(variant="A", output_path=target_dir / "plano_a_oficina_base.dxf")
    path_b = _build_office_plan(variant="B", output_path=target_dir / "plano_b_oficina_remodelacion.dxf")
    return path_a, path_b


if __name__ == "__main__":
    p_a, p_b = generate_sample_plans()
    print(f"Planos DXF de prueba generados:\n- {p_a}\n- {p_b}")
