"""Gestión del catálogo configurable de salidas, accesorios, tuberías y parámetros eléctricos.

Persiste la configuración en JSON local (`data/catalog.json`) sin hardcodear
tipos de salidas, accesorios ni materiales de tubería.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any


DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "catalog.json"

DEFAULT_CATALOG: dict[str, Any] = {
    "catalog_version": "1.0",
    "general_settings": {
        "default_waste_pct": 10.0,
        "branch_voltage_drop_limit_pct": 3.0,
        "total_voltage_drop_limit_pct": 5.0,
        "feeder_voltage_drop_pct": 1.2,
        "ambient_temp_c": 30.0,
        "conductor_material": "Cu",
        "default_panel_voltage_v": 208.0,
        "default_panel_phases": 3,
        "max_outlets_per_lighting_circuit": 12,
        "max_outlets_per_receptacle_circuit": 8,
    },
    "outlet_types": [
        {
            "id": "luminaria_led",
            "name": "Luminaria LED",
            "category": "Iluminación",
            "detection_rules": {
                "block_names": ["LUM_*", "LUMINARIA*", "LIGHT_*", "PANEL_LED*"],
                "layers": ["E-ILUM*", "E-ALUMBRADO*", "ILUMINACION*"],
                "text_patterns": ["LUM", "L-*"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 40.0,
                "power_unit": "W",
                "power_factor": 0.95,
                "voltage_v": 120.0,
                "phases": 1,
                "demand_factor": 1.0,
                "continuous_load": True,
                "vertical_drop_m": 0.6,
                "circuit_group": "Iluminación",
                "wire_gauge_awg": "14",
                "conductors_per_circuit": {"phase": 1, "neutral": 1, "ground": 1},
            },
            "accessories": [
                {"name": 'Cajetín octogonal metálico 4"', "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Chicote flexible / cable encauchetado", "unit": "m", "qty_per_outlet": 1.5},
                {"name": "Conectores / borneras rápidas", "unit": "und", "qty_per_outlet": 3.0},
            ],
        },
        {
            "id": "tomacorriente_normal",
            "name": "Tomacorriente Normal Doble",
            "category": "Tomacorrientes",
            "detection_rules": {
                "block_names": ["TOMA_NORM*", "TOMA_DOB*", "OUTLET_NORM*", "RECEPTACLE*"],
                "layers": ["E-TOMA-NORM*", "E-TOMAS*", "TOMACORRIENTES*"],
                "text_patterns": ["TN", "T-*"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 180.0,
                "power_unit": "VA",
                "power_factor": 0.9,
                "voltage_v": 120.0,
                "phases": 1,
                "demand_factor": 0.7,
                "continuous_load": False,
                "vertical_drop_m": 1.8,
                "circuit_group": "Tomas Normales",
                "wire_gauge_awg": "12",
                "conductors_per_circuit": {"phase": 1, "neutral": 1, "ground": 1},
            },
            "accessories": [
                {"name": 'Caja rectangular metálica 4x2"', "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Placa tomacorriente doble polarizada", "unit": "und", "qty_per_outlet": 1.0},
                {"name": 'Conector EMT / PVC 3/4"', "unit": "und", "qty_per_outlet": 1.0},
            ],
        },
        {
            "id": "tomacorriente_ups",
            "name": "Tomacorriente Regulado / UPS",
            "category": "Regulado",
            "detection_rules": {
                "block_names": ["TOMA_UPS*", "TOMA_REG*", "UPS_OUTLET*"],
                "layers": ["E-TOMA-UPS*", "E-REGULADO*", "UPS*"],
                "text_patterns": ["UPS", "TR-*"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 300.0,
                "power_unit": "VA",
                "power_factor": 0.95,
                "voltage_v": 120.0,
                "phases": 1,
                "demand_factor": 0.85,
                "continuous_load": True,
                "vertical_drop_m": 1.8,
                "circuit_group": "Tomas Reguladas UPS",
                "wire_gauge_awg": "12",
                "conductors_per_circuit": {"phase": 1, "neutral": 1, "ground": 1},
            },
            "accessories": [
                {"name": 'Caja rectangular profunda 4x2"', "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Tomacorriente grado hospitalario / naranja UPS", "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Placa identificadora naranja", "unit": "und", "qty_per_outlet": 1.0},
            ],
        },
        {
            "id": "caja_piso",
            "name": "Caja de Piso (Fuerza + Datos)",
            "category": "Tomacorrientes",
            "detection_rules": {
                "block_names": ["CAJA_PISO*", "FLOOR_BOX*", "CP_*"],
                "layers": ["E-CAJA-PISO*", "E-PISO*"],
                "text_patterns": ["CP-*", "CAJA PISO"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 360.0,
                "power_unit": "VA",
                "power_factor": 0.9,
                "voltage_v": 120.0,
                "phases": 1,
                "demand_factor": 0.75,
                "continuous_load": False,
                "vertical_drop_m": 0.4,
                "circuit_group": "Cajas de Piso",
                "wire_gauge_awg": "12",
                "conductors_per_circuit": {"phase": 1, "neutral": 1, "ground": 1},
            },
            "accessories": [
                {"name": "Caja de piso metálica hermética 2 compartimentos", "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Toma doble dúplex para caja de piso", "unit": "und", "qty_per_outlet": 2.0},
                {"name": 'Conector líquido hermético 3/4"', "unit": "und", "qty_per_outlet": 2.0},
            ],
        },
        {
            "id": "aire_acondicionado",
            "name": "Aire Acondicionado (Minisplit / Unidad)",
            "category": "Climatización",
            "detection_rules": {
                "block_names": ["AC_*", "HVAC_*", "AIRE_*", "MINISPLIT*"],
                "layers": ["E-AC*", "E-HVAC*", "E-FUERZA-AC*"],
                "text_patterns": ["AC-*", "A/C", "AA-*"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 2400.0,
                "power_unit": "W",
                "power_factor": 0.88,
                "voltage_v": 208.0,
                "phases": 2,
                "demand_factor": 1.0,
                "continuous_load": True,
                "vertical_drop_m": 2.2,
                "circuit_group": "Climatización",
                "wire_gauge_awg": "10",
                "conductors_per_circuit": {"phase": 2, "neutral": 0, "ground": 1},
            },
            "accessories": [
                {"name": 'Caja de paso NEMA 3R 6x6"', "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Desconectador / Breaker local 2x30A NEMA 3R", "unit": "und", "qty_per_outlet": 1.0},
                {"name": 'Coraza flexible liquid-tight 3/4"', "unit": "m", "qty_per_outlet": 1.2},
            ],
        },
        {
            "id": "tablero_distribucion",
            "name": "Tablero Eléctrico de Distribución",
            "category": "Tableros",
            "detection_rules": {
                "block_names": ["TABLERO*", "PANEL_*", "TD_*", "TDA*"],
                "layers": ["E-TABLERO*", "E-PANEL*"],
                "text_patterns": ["TD-*", "TABLERO", "TDA"],
                "match_mode": "any",
            },
            "electrical": {
                "power_value": 0.0,
                "power_unit": "VA",
                "power_factor": 1.0,
                "voltage_v": 208.0,
                "phases": 3,
                "demand_factor": 1.0,
                "continuous_load": False,
                "vertical_drop_m": 1.5,
                "circuit_group": "Tableros",
                "wire_gauge_awg": "4",
                "conductors_per_circuit": {"phase": 3, "neutral": 1, "ground": 1},
            },
            "accessories": [
                {"name": "Barra de tierra aislada + bornes", "unit": "und", "qty_per_outlet": 1.0},
                {"name": "Etiqueta acrílica de identificación y directorio", "unit": "und", "qty_per_outlet": 1.0},
            ],
        },
    ],
    "conduit_types": [
        {
            "id": "pvc_3_4",
            "name": 'Tubería PVC Conduit 3/4"',
            "material": "PVC",
            "diameter": '3/4"',
            "layer_patterns": ["E-TUB-PVC*", "*PVC*", "E-CONDUIT-PVC*"],
            "waste_pct": 10.0,
            "default_circuit_type": "Tomacorrientes / General",
            "conductors_bundle": {"phase": 1, "neutral": 1, "ground": 1},
            "cost_per_m": 2.1,
        },
        {
            "id": "emt_3_4",
            "name": 'Tubería EMT Metálica 3/4"',
            "material": "EMT",
            "diameter": '3/4"',
            "layer_patterns": ["E-TUB-EMT*", "*EMT*", "E-CONDUIT-EMT*"],
            "waste_pct": 10.0,
            "default_circuit_type": "Iluminación / Cielorraso",
            "conductors_bundle": {"phase": 1, "neutral": 1, "ground": 1},
            "cost_per_m": 3.4,
        },
        {
            "id": "imc_1",
            "name": 'Tubería IMC Galvanizada 1"',
            "material": "IMC",
            "diameter": '1"',
            "layer_patterns": ["E-TUB-IMC*", "*IMC*", "E-ACOMETIDA*"],
            "waste_pct": 8.0,
            "default_circuit_type": "Fuerza / Acometida",
            "conductors_bundle": {"phase": 2, "neutral": 1, "ground": 1},
            "cost_per_m": 6.8,
        },
    ],
}


def slugify_id(text: str) -> str:
    """Genera un identificador limpio a partir de un nombre legible."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return slug or "item"


def parse_pattern_list(raw: str | list[str]) -> list[str]:
    """Convierte una cadena separada por comas o lista en una lista limpia de patrones."""
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [part.strip() for part in str(raw).split(",") if part.strip()]


class CatalogManager:
    """Administra la carga, validación, consulta y modificación del catálogo JSON."""

    def __init__(self, catalog_path: str | Path | None = None) -> None:
        self.catalog_path = Path(catalog_path) if catalog_path else DEFAULT_CATALOG_PATH
        self.catalog: dict[str, Any] = self.load()

    def load(self) -> dict[str, Any]:
        """Carga el catálogo desde disco o inicializa el catálogo por defecto."""
        if not self.catalog_path.exists():
            self.catalog = copy.deepcopy(DEFAULT_CATALOG)
            self.save()
            return self.catalog

        with self.catalog_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)

        self.catalog = self._normalize_catalog(data)
        return self.catalog

    def save(self) -> None:
        """Guarda el catálogo actual en JSON formateado."""
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        with self.catalog_path.open("w", encoding="utf-8") as fh:
            json.dump(self.catalog, fh, indent=2, ensure_ascii=False)

    def reset_to_default(self) -> dict[str, Any]:
        """Restaura el catálogo predeterminado y lo guarda en disco."""
        self.catalog = copy.deepcopy(DEFAULT_CATALOG)
        self.save()
        return self.catalog

    def export_json(self) -> str:
        """Devuelve el catálogo actual serializado como JSON."""
        return json.dumps(self.catalog, indent=2, ensure_ascii=False)

    def import_json(self, json_text: str) -> dict[str, Any]:
        """Importa y valida un catálogo desde texto JSON."""
        parsed = json.loads(json_text)
        self.catalog = self._normalize_catalog(parsed)
        self.save()
        return self.catalog

    # ------------------------------------------------------------------
    # Configuración general
    # ------------------------------------------------------------------
    def get_general_settings(self) -> dict[str, Any]:
        return dict(self.catalog.get("general_settings", {}))

    def update_general_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        settings = self.catalog.setdefault("general_settings", {})
        settings.update(updates)
        self.save()
        return settings

    # ------------------------------------------------------------------
    # CRUD de tipos de salidas / equipos
    # ------------------------------------------------------------------
    def list_outlet_types(self) -> list[dict[str, Any]]:
        return list(self.catalog.get("outlet_types", []))

    def get_outlet_type(self, outlet_id: str) -> dict[str, Any] | None:
        for item in self.catalog.get("outlet_types", []):
            if item.get("id") == outlet_id:
                return item
        return None

    def upsert_outlet_type(self, outlet_data: dict[str, Any]) -> dict[str, Any]:
        """Agrega o actualiza un tipo de salida según su `id`."""
        normalized = self._normalize_outlet_type(outlet_data)
        outlets = self.catalog.setdefault("outlet_types", [])
        for idx, existing in enumerate(outlets):
            if existing.get("id") == normalized["id"]:
                outlets[idx] = normalized
                self.save()
                return normalized
        outlets.append(normalized)
        self.save()
        return normalized

    def delete_outlet_type(self, outlet_id: str) -> bool:
        """Elimina un tipo de salida por `id`."""
        outlets = self.catalog.get("outlet_types", [])
        new_outlets = [o for o in outlets if o.get("id") != outlet_id]
        if len(new_outlets) == len(outlets):
            return False
        self.catalog["outlet_types"] = new_outlets
        self.save()
        return True

    def add_pattern_to_outlet(
        self,
        outlet_id: str,
        *,
        block_pattern: str | None = None,
        layer_pattern: str | None = None,
        text_pattern: str | None = None,
    ) -> dict[str, Any]:
        """Agrega rápidamente una regla de bloque, capa o texto a una salida existente."""
        outlet = self.get_outlet_type(outlet_id)
        if not outlet:
            raise KeyError(f"Tipo de salida no encontrado: {outlet_id}")

        rules = outlet.setdefault("detection_rules", {})
        if block_pattern:
            blocks = rules.setdefault("block_names", [])
            if block_pattern not in blocks:
                blocks.append(block_pattern)
        if layer_pattern:
            layers = rules.setdefault("layers", [])
            if layer_pattern not in layers:
                layers.append(layer_pattern)
        if text_pattern:
            texts = rules.setdefault("text_patterns", [])
            if text_pattern not in texts:
                texts.append(text_pattern)
        self.save()
        return outlet

    # ------------------------------------------------------------------
    # CRUD de accesorios por salida
    # ------------------------------------------------------------------
    def set_outlet_accessories(
        self, outlet_id: str, accessories: list[dict[str, Any]]
    ) -> dict[str, Any]:
        outlet = self.get_outlet_type(outlet_id)
        if not outlet:
            raise KeyError(f"Tipo de salida no encontrado: {outlet_id}")
        outlet["accessories"] = [self._normalize_accessory(a) for a in accessories if str(a.get("name", "")).strip()]
        self.save()
        return outlet

    def add_accessory_to_outlet(
        self, outlet_id: str, name: str, unit: str = "und", qty_per_outlet: float = 1.0
    ) -> dict[str, Any]:
        outlet = self.get_outlet_type(outlet_id)
        if not outlet:
            raise KeyError(f"Tipo de salida no encontrado: {outlet_id}")
        acc = self._normalize_accessory({"name": name, "unit": unit, "qty_per_outlet": qty_per_outlet})
        outlet.setdefault("accessories", []).append(acc)
        self.save()
        return outlet

    def remove_accessory_from_outlet(self, outlet_id: str, index: int) -> dict[str, Any]:
        outlet = self.get_outlet_type(outlet_id)
        if not outlet:
            raise KeyError(f"Tipo de salida no encontrado: {outlet_id}")
        accessories = outlet.get("accessories", [])
        if 0 <= index < len(accessories):
            accessories.pop(index)
            self.save()
        return outlet

    # ------------------------------------------------------------------
    # CRUD de tipos / materiales de tubería
    # ------------------------------------------------------------------
    def list_conduit_types(self) -> list[dict[str, Any]]:
        return list(self.catalog.get("conduit_types", []))

    def get_conduit_type(self, conduit_id: str) -> dict[str, Any] | None:
        for item in self.catalog.get("conduit_types", []):
            if item.get("id") == conduit_id:
                return item
        return None

    def upsert_conduit_type(self, conduit_data: dict[str, Any]) -> dict[str, Any]:
        """Agrega o actualiza un tipo de tubería (PVC, EMT, IMC, etc.)."""
        normalized = self._normalize_conduit_type(conduit_data)
        conduits = self.catalog.setdefault("conduit_types", [])
        for idx, existing in enumerate(conduits):
            if existing.get("id") == normalized["id"]:
                conduits[idx] = normalized
                self.save()
                return normalized
        conduits.append(normalized)
        self.save()
        return normalized

    def delete_conduit_type(self, conduit_id: str) -> bool:
        """Elimina un tipo de tubería por `id`."""
        conduits = self.catalog.get("conduit_types", [])
        new_conduits = [c for c in conduits if c.get("id") != conduit_id]
        if len(new_conduits) == len(conduits):
            return False
        self.catalog["conduit_types"] = new_conduits
        self.save()
        return True

    def add_layer_to_conduit(self, conduit_id: str, layer_pattern: str) -> dict[str, Any]:
        conduit = self.get_conduit_type(conduit_id)
        if not conduit:
            raise KeyError(f"Tipo de tubería no encontrado: {conduit_id}")
        layers = conduit.setdefault("layer_patterns", [])
        if layer_pattern not in layers:
            layers.append(layer_pattern)
            self.save()
        return conduit

    # ------------------------------------------------------------------
    # Normalización interna
    # ------------------------------------------------------------------
    def _normalize_catalog(self, data: dict[str, Any]) -> dict[str, Any]:
        base = copy.deepcopy(DEFAULT_CATALOG)
        merged_settings = dict(base["general_settings"])
        merged_settings.update(data.get("general_settings", {}))

        outlets = [self._normalize_outlet_type(o) for o in data.get("outlet_types", [])]
        conduits = [self._normalize_conduit_type(c) for c in data.get("conduit_types", [])]

        return {
            "catalog_version": str(data.get("catalog_version", "1.0")),
            "general_settings": merged_settings,
            "outlet_types": outlets,
            "conduit_types": conduits,
        }

    def _normalize_outlet_type(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name", "Salida Eléctrica")).strip() or "Salida Eléctrica"
        outlet_id = slugify_id(str(data.get("id") or name))
        rules = data.get("detection_rules", {})
        elec = data.get("electrical", {})
        conductors = elec.get("conductors_per_circuit", {})
        phases = int(elec.get("phases", 1))
        phases = phases if phases in (1, 2, 3) else 1

        default_neutral = 0 if phases == 2 else 1
        return {
            "id": outlet_id,
            "name": name,
            "category": str(data.get("category", "General")).strip() or "General",
            "detection_rules": {
                "block_names": parse_pattern_list(rules.get("block_names", [])),
                "layers": parse_pattern_list(rules.get("layers", [])),
                "text_patterns": parse_pattern_list(rules.get("text_patterns", [])),
                "match_mode": str(rules.get("match_mode", "any")).lower(),
            },
            "electrical": {
                "power_value": max(0.0, float(elec.get("power_value", 0.0))),
                "power_unit": "VA" if str(elec.get("power_unit", "W")).upper() == "VA" else "W",
                "power_factor": min(1.0, max(0.1, float(elec.get("power_factor", 0.9)))),
                "voltage_v": max(1.0, float(elec.get("voltage_v", 120.0))),
                "phases": phases,
                "demand_factor": min(1.0, max(0.0, float(elec.get("demand_factor", 1.0)))),
                "continuous_load": bool(elec.get("continuous_load", False)),
                "vertical_drop_m": max(0.0, float(elec.get("vertical_drop_m", 1.5))),
                "circuit_group": str(elec.get("circuit_group", data.get("category", "General"))).strip() or "General",
                "wire_gauge_awg": str(elec.get("wire_gauge_awg", "12")).strip() or "12",
                "conductors_per_circuit": {
                    "phase": max(1, int(conductors.get("phase", phases))),
                    "neutral": max(0, int(conductors.get("neutral", default_neutral))),
                    "ground": max(0, int(conductors.get("ground", 1))),
                },
            },
            "accessories": [
                self._normalize_accessory(a)
                for a in data.get("accessories", [])
                if str(a.get("name", "")).strip()
            ],
        }

    def _normalize_accessory(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": str(data.get("name", "")).strip(),
            "unit": str(data.get("unit", "und")).strip() or "und",
            "qty_per_outlet": max(0.0, float(data.get("qty_per_outlet", 1.0))),
        }

    def _normalize_conduit_type(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name", "Tubería")).strip() or "Tubería"
        conduit_id = slugify_id(str(data.get("id") or name))
        bundle = data.get("conductors_bundle", {})
        return {
            "id": conduit_id,
            "name": name,
            "material": str(data.get("material", "PVC")).strip().upper() or "PVC",
            "diameter": str(data.get("diameter", '3/4"')).strip() or '3/4"',
            "layer_patterns": parse_pattern_list(data.get("layer_patterns", [])),
            "waste_pct": max(0.0, float(data.get("waste_pct", 10.0))),
            "default_circuit_type": str(data.get("default_circuit_type", "General")).strip() or "General",
            "conductors_bundle": {
                "phase": max(0, int(bundle.get("phase", 1))),
                "neutral": max(0, int(bundle.get("neutral", 1))),
                "ground": max(0, int(bundle.get("ground", 1))),
            },
            "cost_per_m": max(0.0, float(data.get("cost_per_m", 0.0))),
        }
