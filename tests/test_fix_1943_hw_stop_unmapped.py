"""v1.9.43 (#69): hot water Stop without a mapped period entity (47134).

droidgren's F750 diagnostics (19 Dec) had hotwater_period empty with the
price-level strategy: Stop was decided, but only Economy was written and
nothing said why. The field was also hidden unless the strategy was VV-AI.
"""

from __future__ import annotations

import asyncio
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nibepilot"))

from backend.config_store import DEFAULT_CONFIG  # noqa: E402
from backend.ha_client import HomeAssistantClient  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _cfg() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["operation_mode"] = "active"
    cfg["pump_profile"].update({"model_id": "f750", "pump_series": "f_series", "connection_type": "nibegw"})
    cfg["entities"]["hotwater_period"] = ""
    return cfg


class TestHwStopUnmapped1943(unittest.TestCase):
    def _ha(self) -> HomeAssistantClient:
        ha = HomeAssistantClient()
        ha.base_url = "http://fake-ha/api"
        ha.token = "tok"
        ha.mode = "supervisor"

        async def fake_http(method, path, payload=None, timeout=8.0):
            return {}

        ha._http = fake_http  # type: ignore[method-assign]
        return ha

    def _run(self, ha: HomeAssistantClient, block: bool) -> None:
        ev = {"combined": {"auto_heating_enabled": False}, "hotwater": {"enabled": True, "block_hw": block, "strategy": "price_levels"}}
        asyncio.run(ha.apply_controls(_cfg(), ev))

    def test_stop_without_period_logs_once_per_episode(self) -> None:
        ha = self._ha()
        with self.assertLogs("nibepilot.ha", level="WARNING") as cm:
            self._run(ha, True)
            self._run(ha, True)
            self._run(ha, False)
            self._run(ha, True)
        hits = [line for line in cm.output if "47134" in line]
        self.assertEqual(len(hits), 2)

    def test_period_field_shown_for_every_nibegw_strategy(self) -> None:
        js = (ROOT / "nibepilot" / "frontend" / "js" / "forms.js").read_text(encoding="utf-8")
        line = next(x for x in js.splitlines() if '["hw", "hotwater_period"' in x)
        self.assertNotIn('hwStrategy === "vv_ai"', line)
        self.assertIn('connType === "nibegw"', line)


if __name__ == "__main__":
    unittest.main()
