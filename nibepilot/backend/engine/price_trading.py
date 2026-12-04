"""NibePi electricity trading price-level algorithm (5 levels with separate heat & HW horizons).

Ported directly from `fnordpojk/node-red-contrib-nibepi/lib/price-trading.js` and
`hourlyFromQuarters()` in `lib/price.js`:
- Quarter-hour (15-min) spot prices are aggregated into stable hourly averages BEFORE
  trading optimization, preventing 15-minute compressor chatter and ensuring multi-day
  trading windows are never truncated.
"""

from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple


LEVEL_ORDER = ("VERY_CHEAP", "CHEAP", "NORMAL", "EXPENSIVE", "VERY_EXPENSIVE")


def _aggregate_slots_hourly(
    slots: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[int]]:
    """Aggregate 15-min (or sub-hourly) slots into stable hourly buckets (NibePi hourlyFromQuarters).

    Returns `(hourly_slots, slot_to_hour_index)`.
    """
    if not slots:
        return [], []

    buckets: Dict[int, List[float]] = {}
    hour_keys_order: List[int] = []
    slot_hour_key: List[int] = []

    for s in slots:
        st = float(s.get("start_ts", 0.0))
        h_key = int(st // 3600)
        if h_key not in buckets:
            buckets[h_key] = []
            hour_keys_order.append(h_key)
        buckets[h_key].append(float(s.get("adj_price", s.get("price", 0.0))))
        slot_hour_key.append(h_key)

    key_to_idx = {hk: idx for idx, hk in enumerate(hour_keys_order)}
    hourly_slots = [
        {
            "start_ts": float(hk * 3600),
            "end_ts": float((hk + 1) * 3600),
            "adj_price": sum(buckets[hk]) / len(buckets[hk]),
        }
        for hk in hour_keys_order
    ]
    slot_to_hour = [key_to_idx[hk] for hk in slot_hour_key]
    return hourly_slots, slot_to_hour


def optimize_electricity_trading(
    slots: List[Dict[str, Any]],
    window_hours: float = 12.0,
    min_spread_sek: float = 0.20,
) -> Tuple[Set[int], Set[int], List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Find optimal non-overlapping buy (valley) and sell (peak) indices across hourly price slots."""
    if len(slots) < 2:
        return set(), set(), [], []

    prices = [float(s["adj_price"]) for s in slots]
    if max(prices) - min(prices) <= min_spread_sek:
        return set(), set(), [], []

    dur_sec = max(600.0, float(slots[1]["start_ts"]) - float(slots[0]["start_ts"]))
    slots_in_window = max(2, int(round((window_hours * 3600.0) / dur_sec)))

    indexed_sorted = sorted(enumerate(prices), key=lambda item: item[1])
    opportunities: List[Tuple[int, int, float]] = []

    for buy_idx, buy_val in indexed_sorted:
        start_idx = max(0, buy_idx - slots_in_window + 1)
        end_idx = min(len(prices), buy_idx + slots_in_window)
        for sell_idx in range(start_idx, end_idx):
            if sell_idx == buy_idx:
                continue
            spread = prices[sell_idx] - buy_val
            if spread > min_spread_sek:
                opportunities.append((buy_idx, sell_idx, spread))

    if not opportunities:
        return set(), set(), [], []

    opportunities.sort(key=lambda op: op[2], reverse=True)
    top_ops = opportunities[:200]

    best_combo: List[Tuple[int, int, float]] = []
    best_profit = -1.0

    for i, seed in enumerate(top_ops):
        combo = [seed]
        used_indices = {seed[0], seed[1]}
        profit = seed[2]
        for j, cand in enumerate(top_ops):
            if i == j:
                continue
            if cand[0] not in used_indices and cand[1] not in used_indices:
                combo.append(cand)
                used_indices.add(cand[0])
                used_indices.add(cand[1])
                profit += cand[2]
        if profit > best_profit:
            best_profit = profit
            best_combo = combo

    buys = [(b, prices[b]) for b, _, _ in best_combo]
    sells = [(s, prices[s]) for _, s, _ in best_combo]
    return {b for b, _ in buys}, {s for s, _ in sells}, buys, sells


def classify_price_levels(
    slots: List[Dict[str, Any]],
    window_hours: float = 12.0,
    min_spread_sek: float = 0.20,
) -> List[str]:
    """Return one of VERY_CHEAP, CHEAP, NORMAL, EXPENSIVE, VERY_EXPENSIVE per slot.

    Sub-hourly (15-min) slots are automatically aggregated into hourly averages first
    just like NibePi's `hourlyFromQuarters()`, then projected back to every slot.
    """
    if not slots:
        return []

    hourly_slots, slot_to_hour = _aggregate_slots_hourly(slots)
    _, _, buys, sells = optimize_electricity_trading(hourly_slots, window_hours, min_spread_sek)
    if not buys and not sells:
        return ["NORMAL"] * len(slots)

    buys_sorted = sorted(buys, key=lambda x: x[1])
    sells_sorted = sorted(sells, key=lambda x: x[1])
    b_mid = max(1, len(buys_sorted) // 2) if len(buys_sorted) == 1 else len(buys_sorted) // 2
    s_mid = len(sells_sorted) // 2

    very_cheap = {idx for idx, _ in buys_sorted[:b_mid]}
    cheap = {idx for idx, _ in buys_sorted[b_mid:]}
    expensive = {idx for idx, _ in sells_sorted[:s_mid]}
    very_expensive = {idx for idx, _ in sells_sorted[s_mid:]}

    hourly_levels: List[str] = []
    for i in range(len(hourly_slots)):
        if i in very_cheap:
            hourly_levels.append("VERY_CHEAP")
        elif i in cheap:
            hourly_levels.append("CHEAP")
        elif i in very_expensive:
            hourly_levels.append("VERY_EXPENSIVE")
        elif i in expensive:
            hourly_levels.append("EXPENSIVE")
        else:
            hourly_levels.append("NORMAL")

    return [hourly_levels[h_idx] for h_idx in slot_to_hour]
