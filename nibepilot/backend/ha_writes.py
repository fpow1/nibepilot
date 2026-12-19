"""Low-level Home Assistant write helpers with change detection (split from ha_client in v1.9.22)."""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, Optional

from backend.engine.safety_validator import SafetyValidator
from backend.ha_common import (  # noqa: F401
    _WRITE_CTX,
    _parse_float,
    logger,
)


def _quantize_to_step(value: float, step_v: Optional[float], min_v: Optional[float], max_v: Optional[float]) -> float:
    """Round half up (away from zero) to the entity's own step, as the pump stores it."""
    if step_v is None or step_v <= 0:
        return value
    base = min_v if min_v is not None else 0.0
    # v1.9.38: when the entity's grid includes 0 (min is a whole number of
    # steps, e.g. -10 with step 1), round on that grid around 0 so halves go
    # away from zero in both directions (-2.5 -> -3), as documented. Rounding
    # from min turned -0.5 into 0 and -2.5 into -2.
    if abs(base / step_v - round(base / step_v)) < 1e-9:
        base = 0.0
    q_step = (value - base) / step_v
    n_steps = math.floor(q_step + 0.5 + 1e-12) if q_step >= 0 else -math.floor(-q_step + 0.5 + 1e-12)
    value = base + n_steps * step_v
    step_str = f"{step_v:.6f}".rstrip("0").rstrip(".")
    decimals = len(step_str.split(".", 1)[1]) if "." in step_str else 0
    value = round(value, min(4, decimals))
    if min_v is not None:
        value = max(min_v, value)
    if max_v is not None:
        value = min(max_v, value)
    return value


class WritePrimitivesMixin:
    def _value_as_written(self, entity_id: str, value: float) -> float:
        """The value _set_number_if_changed would send for this entity (step-rounded).
        Used to recognise a rewrite of a target that is already on its way."""
        attrs = (self._last_states_cache.get(entity_id) or {}).get("attributes") or {}
        step_v = _parse_float(attrs.get("step"))
        return _quantize_to_step(value, step_v, _parse_float(attrs.get("min")), _parse_float(attrs.get("max")))


    async def _ensure_entity_cached(self, entity_id: str, max_age_sec: float = 300.0) -> Optional[Dict[str, Any]]:
        if entity_id in self._last_states_cache:
            fetched_at = self._cache_fetched_at.get(entity_id)
            if fetched_at is None or (time.monotonic() - fetched_at) <= max_age_sec:
                return self._last_states_cache[entity_id]
        if not self.is_connected_to_ha:
            return None
        _, fetched, _ = await self._fetch_single_entity(entity_id)
        if fetched is not None:
            self._last_states_cache[entity_id] = fetched
            self._cache_fetched_at[entity_id] = time.monotonic()
            return fetched
        self._last_states_cache.pop(entity_id, None)
        self._cache_fetched_at.pop(entity_id, None)
        return None

    def _is_entity_unavailable(self, entity_id: str) -> bool:
        st = self._last_states_cache.get(entity_id)
        if not st:
            return False
        return str(st.get("state", "")).strip().lower() in ("unavailable", "unknown")

    async def _set_number_if_changed(self, entity_id: str, value: float, tol: float = 0.05) -> bool:
        domain = entity_id.split(".")[0] if "." in entity_id else ""
        if domain not in ("number", "input_number", "climate") or not math.isfinite(float(value)):
            logger.warning("Skipping write to %s: incompatible numeric domain or value", entity_id)
            return False
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        attrs = (self._last_states_cache.get(entity_id) or {}).get("attributes") or {}
        if "min" in attrs and attrs["min"] is not None and _parse_float(attrs["min"]) is None:
            logger.warning("Skipping write to %s: unparseable min attribute (%r)", entity_id, attrs["min"])
            return False
        if "max" in attrs and attrs["max"] is not None and _parse_float(attrs["max"]) is None:
            logger.warning("Skipping write to %s: unparseable max attribute (%r)", entity_id, attrs["max"])
            return False
        min_v = _parse_float(attrs.get("min"))
        max_v = _parse_float(attrs.get("max"))
        if min_v is not None and max_v is not None and min_v > max_v:
            logger.warning("Skipping write to %s: invalid min/max range (%s > %s)", entity_id, min_v, max_v)
            return False
        if "step" in attrs and attrs["step"] is not None:
            step_v = _parse_float(attrs["step"])
            if step_v is None or step_v <= 0:
                logger.warning("Skipping write to %s: invalid step attribute (%r)", entity_id, attrs["step"])
                return False
        else:
            step_v = None
        # v1.9.15: never clamp. A value outside the entity's own range means
        # the wrong entity or a wrong calculation, and clamping turned that
        # into a real write (S735: max supply S1 ended at its 20 °C minimum).
        if (min_v is not None and value < min_v - 1e-9) or (max_v is not None and value > max_v + 1e-9):
            logger.warning(
                "Refusing write to %s (%s): %s is outside the entity range %s..%s",
                entity_id, w_key, value, min_v, max_v,
            )
            self.last_error = f"Skrivning avvisad: {entity_id} = {value} ligger utanför {min_v}..{max_v}"
            return False
        value = _quantize_to_step(value, step_v, min_v, max_v)
        cur = self._cached_float(entity_id)
        if cur is not None and abs(cur - value) < tol:
            return False
        service = "set_value" if domain in ("number", "input_number") else "set_temperature"
        payload_key = "value" if service == "set_value" else "temperature"
        await self._http("POST", f"/services/{domain}/{service}", {"entity_id": entity_id, payload_key: value})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = str(value)
        self._cache_fetched_at[entity_id] = time.monotonic()
        # Every write of ours (cycle, base-offset dial, failsafe restore)
        # is the new baseline, so it is never mistaken for an outside change.
        self._known_values[entity_id] = str(value)
        if hasattr(self, "_own_write_at"):
            self._own_write_at[entity_id] = time.monotonic()
        if hasattr(self, "_persist_own_write"):
            self._persist_own_write(entity_id, value)
        logger.info("Wrote %s = %s (was %s)", entity_id, value, cur)
        return True

    async def _sync_away_mode_switch_if_changed(self, entity_id: str, turn_on: bool) -> bool:
        """Mirror NibePilot away mode to a user-owned Home Assistant switch/input_boolean helper."""
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
        if domain not in ("switch", "input_boolean"):
            return False
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping away helper sync %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        cur_str = (self._cached_state_str(entity_id) or "").lower()
        want_str = "on" if turn_on else "off"
        if cur_str == want_str:
            return False
        svc = "turn_on" if turn_on else "turn_off"
        await self._http("POST", f"/services/{domain}/{svc}", {"entity_id": entity_id})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = want_str
        self._cache_fetched_at[entity_id] = time.monotonic()
        logger.info("Synced away helper %s -> %s (was %s)", entity_id, want_str, cur_str)
        return True

    async def _trigger_entity_if_changed(
        self, entity_id: str, turn_on: bool, force_button: bool = False
    ) -> bool:
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        domain = entity_id.split(".")[0]
        if domain == "button":
            if turn_on or force_button:
                await self._http("POST", "/services/button/press", {"entity_id": entity_id})
                logger.info("Pressed button %s", entity_id)
                return True
            return False
        if domain in ("switch", "input_boolean"):
            cur_str = (self._cached_state_str(entity_id) or "").lower()
            want_str = "on" if turn_on else "off"
            if cur_str == want_str:
                return False
            svc = "turn_on" if turn_on else "turn_off"
            await self._http("POST", f"/services/{domain}/{svc}", {"entity_id": entity_id})
            self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {}})["state"] = want_str
            self._cache_fetched_at[entity_id] = time.monotonic()
            logger.info("Switched %s -> %s (was %s)", entity_id, want_str, cur_str)
            return True
        return False

    async def _select_option_fuzzy_if_changed(self, entity_id: str, canonical: str) -> bool:
        st = await self._ensure_entity_cached(entity_id)
        if self.is_connected_to_ha and st is None:
            logger.warning("Skipping write to %s: entity state could not be fetched from HA", entity_id)
            return False
        if self._is_entity_unavailable(entity_id):
            return False
        ctx = _WRITE_CTX.get()
        if ctx is None:
            logger.warning("Skipping write to %s: missing Nibe write safety context", entity_id)
            return False
        w_key, w_cfg = ctx
        if not SafetyValidator.entity_target_allowed(w_key, entity_id, config=w_cfg, entity_obj=st):
            logger.warning("Skipping write to %s (%s): failed live HA state safety/semantic check", entity_id, w_key)
            return False
        domain = entity_id.split(".")[0]
        if domain not in ("select", "input_select"):
            return False
        if not st or not st.get("attributes", {}).get("options"):
            _, fetched, _ = await self._fetch_single_entity(entity_id)
            if fetched:
                st = fetched
                self._last_states_cache[entity_id] = fetched
                self._cache_fetched_at[entity_id] = time.monotonic()
        options = (st or {}).get("attributes", {}).get("options", [])
        synonyms = {
            "off": ["off", "av", "från", "0"],
            "one_time": [
                "one time increase",
                "one_time_increase",
                "one time",
                "engångshöjning",
                "engångs",
                "3 timmar",
                "3 hours",
                "3h",
                "3",
                "4",
                "on",
            ],
            "economy": ["economy", "ekonomi", "small", "liten", "low", "0"],
            "normal": ["normal", "medium", "medel", "1"],
            "luxury": ["luxury", "lyx", "large", "stor", "high", "2"],
            "speed_1": ["1", "speed 1", "hastighet 1", "low"],
            "speed_3": ["3", "speed 3", "hastighet 3", "medium", "high"],
            "speed_4": ["4", "speed 4", "hastighet 4", "boost", "max"],
            "auto": ["auto", "automatic", "automatik"],
            "hot_water_only": ["hot water only", "endast varmvatten", "hot water", "varmvatten"],
        }
        canon_l = str(canonical).strip().lower()
        raw_candidates = synonyms.get(canon_l)
        if raw_candidates is None:
            for vals in synonyms.values():
                lowered = [str(v).lower() for v in vals]
                if canon_l in lowered:
                    raw_candidates = lowered
                    break
        candidates = [str(c).strip().lower() for c in (raw_candidates or [canon_l]) if str(c).strip()]
        lowered = [(opt, str(opt).strip().lower()) for opt in options]
        chosen = None
        for cand in candidates:
            for opt, opt_l in lowered:
                if opt_l == cand:
                    chosen = opt
                    break
            if chosen:
                break
        if not chosen:
            for cand in candidates:
                if len(cand) <= 2:
                    continue
                pattern = re.compile(r"(?<![0-9a-zåäö])" + re.escape(cand) + r"(?![0-9a-zåäö])")
                for opt, opt_l in lowered:
                    if pattern.search(opt_l):
                        chosen = opt
                        break
                if chosen:
                    break
        if not chosen:
            return False
        cur_str = (self._cached_state_str(entity_id) or "").lower()
        if cur_str == str(chosen).strip().lower():
            return False
        await self._http("POST", f"/services/{domain}/select_option", {"entity_id": entity_id, "option": chosen})
        self._last_states_cache.setdefault(entity_id, {"entity_id": entity_id, "attributes": {"options": options}})[
            "state"
        ] = str(chosen)
        self._cache_fetched_at[entity_id] = time.monotonic()
        logger.info("Selected %s = '%s' (was '%s')", entity_id, chosen, cur_str)
        return True
