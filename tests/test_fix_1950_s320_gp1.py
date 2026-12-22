"""v1.9.50 (#58): Accept GP1 register 31637 on VVM S320/S325/S2125 (not SMO S40 GP12 or other S-models)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import ConfigStore  # noqa: E402
from backend.entity_specs import (  # noqa: E402
    CONNECTION_PROFILES,
    ENTITY_SPECS,
    resolve_mapping_profile,
    validate_entity_for_profile,
)
from backend.ha_client import HomeAssistantClient  # noqa: E402
from backend.pump_models import export_catalog_for_client  # noqa: E402

ENT_31637 = {
    "entity_id": "sensor.heating_medium_pump_speed_gp1_31637",
    "friendly_name": "Heating medium pump speed (GP1)",
    "unit": "%",
    "domain": "sensor",
}
ENT_31637_GP12 = {
    "entity_id": "sensor.charge_pump_speed_eb101_gp12_31637",
    "friendly_name": "Charge pump speed (EB101-GP12)",
    "unit": "%",
    "domain": "sensor",
}
ENT_31103 = {
    "entity_id": "sensor.heating_medium_pump_speed_gp1_31103",
    "friendly_name": "Heating medium pump speed (GP1)",
    "unit": "%",
    "domain": "sensor",
}


def _prof(model_id: str, conn: str = "modbus_tcp", series: str = "s_series") -> dict:
    return resolve_mapping_profile({
        "pump_profile": {
            "model_id": model_id,
            "connection_type": conn,
            "pump_series": series,
            "climate_systems": 1,
        }
    })


def _discover(entities: List[Dict], model_id: str, conn: str = "modbus_tcp", series: str = "s_series") -> dict:
    ha = HomeAssistantClient()
    ha.base_url = "http://mock-ha"
    ha.token = "mock-token"
    ha.mode = "supervisor"

    async def fake_list() -> List[Dict]:
        return entities

    ha.list_entities = fake_list  # type: ignore[method-assign]
    return asyncio.run(ha.auto_discover(model_id=model_id, connection_type=conn, pump_series=series))


class TestS320Gp1Register31637(unittest.TestCase):
    def test_31637_accepted_only_on_vvm_s_and_custom_not_other_models(self) -> None:
        for mid in ("f2050_vvm_s", "s2125_vvm_s", "custom"):
            prof = _prof(mid)
            self.assertTrue(validate_entity_for_profile("supply_pump_speed", ENT_31637, prof)[0], mid)
            self.assertFalse(validate_entity_for_profile("supply_pump_speed", ENT_31637_GP12, prof)[0], mid)

        for mid in ("smo_s40", "s1255", "s1155", "s1256", "s1156", "s735"):
            prof = _prof(mid)
            self.assertFalse(validate_entity_for_profile("supply_pump_speed", ENT_31637, prof)[0], mid)
            self.assertFalse(validate_entity_for_profile("supply_pump_speed", ENT_31637_GP12, prof)[0], mid)

        # F-series must still reject 31637.
        self.assertFalse(validate_entity_for_profile("supply_pump_speed", ENT_31637, _prof("f1245", "nibegw", "f_series"))[0])

        # 31103 stays valid everywhere it was before.
        for mid in ("f2050_vvm_s", "s2125_vvm_s", "s1255", "s735"):
            self.assertTrue(validate_entity_for_profile("supply_pump_speed", ENT_31103, _prof(mid))[0], mid)

    def test_discovery_prefers_31637_on_vvm_s_keeps_31103_elsewhere(self) -> None:
        both = [ENT_31103, ENT_31637]
        for mid in ("f2050_vvm_s", "s2125_vvm_s"):
            res = _discover(both, mid)
            self.assertEqual(res["matched_entities"].get("supply_pump_speed"), ENT_31637["entity_id"], mid)
        for mid in ("s1255", "s735"):
            res = _discover(both, mid)
            self.assertEqual(res["matched_entities"].get("supply_pump_speed"), ENT_31103["entity_id"], mid)
        # SMO S40 exposes 31637 as EB101-GP12, never GP1.
        res_smo = _discover([ENT_31637_GP12], "smo_s40")
        self.assertIsNone(res_smo["matched_entities"].get("supply_pump_speed"))
        # VVM S with only 31103 still maps 31103.
        res_only_old = _discover([ENT_31103], "f2050_vvm_s")
        self.assertEqual(res_only_old["matched_entities"].get("supply_pump_speed"), ENT_31103["entity_id"])

    def test_existing_31103_mapping_preserved_on_load_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            cs = ConfigStore(data_dir=d)
            cs.update({
                "pump_profile": {
                    "model_id": "f2050_vvm_s",
                    "connection_type": "modbus_tcp",
                    "pump_series": "s_series",
                    "climate_systems": 1,
                },
                "entities": {"supply_pump_speed": ENT_31103["entity_id"]},
            })
            cs2 = ConfigStore(data_dir=d)
            self.assertEqual(cs2.get()["entities"]["supply_pump_speed"], ENT_31103["entity_id"])
            self.assertEqual(cs2.load_warnings, [])

    def test_register_tables_and_catalog_overrides_consistent(self) -> None:
        self.assertEqual(ENTITY_SPECS["supply_pump_speed"]["verified_registers"]["s_series"], ("31103", "31637"))
        self.assertEqual(CONNECTION_PROFILES["modbus_tcp"]["verified_registers"]["supply_pump_speed"], ("31103", "31637"))
        cat = export_catalog_for_client()
        self.assertEqual(cat["model_registers"]["f2050_vvm_s"]["supply_pump_speed"], "31637 / 31103")
        self.assertEqual(cat["model_registers"]["s2125_vvm_s"]["supply_pump_speed"], "31637 / 31103")
        self.assertNotIn("smo_s40", cat["model_registers"])
        self.assertNotIn("s1255", cat["model_registers"])


if __name__ == "__main__":
    unittest.main()
