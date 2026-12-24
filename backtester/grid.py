"""Walk-forward parameter grid and realistic cost model for futures strategies.

All backtest results deduct:
* round-trip taker fees (0.08-0.10% baseline, configured per side),
* entry + exit slippage (0.02-0.05% round-trip baseline),
* perpetual funding every 8 hours.

Out-of-sample and regime validation are provided by ``run_walk_forward`` and
``evaluate_candidate_oos``.  Qualification gates live in ``validate.py``.
"""
from __future__ import annotations

import math
from typing import Any

from analysis.indicators import adx, atr, ema, macd, rsi
from config import constants as C
from utils.helpers import aggregate_candles


def _nearest_levels(candles: list[dict[str, Any]], price: float) -> tuple[float, float]:
    window = candles[-240:]
    support = max(
        (float(candle["low"]) for candle in window if float(candle["low"]) < price),
        default=0.0,
    )
    resistance = min(
        (float(candle["high"]) for candle in window if float(candle["high"]) > price),
        default=0.0,
    )
    return support, resistance


def classify_regime(candles: list[dict[str, Any]]) -> str:
    """Classify recent candles as trending or choppy/sideways."""
    if len(candles) < 30:
        return "unknown"
    closes = [float(c["close"]) for c in candles]
    try:
        adx_value, _, _ = adx(candles)
    except Exception:  # noqa: BLE001
        adx_value = 0.0
    fast = ema(closes, 9)
    slow = ema(closes, 21)
    price = closes[-1] if closes else 0.0
    ema_separation_pct = abs(fast - slow) / price * 100.0 if price > 0 else 0.0
    if adx_value >= 25.0 or ema_separation_pct >= 0.15:
        return "trending"
    return "sideways"


def _empty_metrics(starting_balance: float = 10_000.0) -> dict[str, Any]:
    return {
        "total_trades": 0,
        "wins": 0,
        "losses": 0,
        "win_rate_pct": 0.0,
        "profit_factor": 0.0,
        "max_drawdown_pct": 0.0,
        "expectancy_usdt": 0.0,
        "ending_balance": round(starting_balance, 2),
        "total_fees_usdt": 0.0,
        "total_slippage_usdt": 0.0,
        "total_funding_usdt": 0.0,
        "average_r_multiple": 0.0,
    }


def _aggregate_trades(trades: list[dict[str, Any]],
                      starting_balance: float = 10_000.0) -> dict[str, Any]:
    if not trades:
        return _empty_metrics(starting_balance)
    balance = starting_balance
    peak = balance
    max_drawdown = 0.0
    for trade in trades:
        balance += float(trade["net_pnl_usdt"])
        peak = max(peak, balance)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - balance) / peak * 100.0)
    wins = sum(1 for t in trades if float(t["net_pnl_usdt"]) > 0)
    losses = len(trades) - wins
    gross_profit = sum(float(t["net_pnl_usdt"]) for t in trades if float(t["net_pnl_usdt"]) > 0)
    gross_loss = -sum(float(t["net_pnl_usdt"]) for t in trades if float(t["net_pnl_usdt"]) < 0)
    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    else:
        profit_factor = 999.0 if gross_profit > 0 else 0.0
    win_rate = wins / len(trades) * 100.0
    total_fees = sum(float(t.get("entry_fee_usdt", 0.0)) + float(t.get("exit_fee_usdt", 0.0))
                     for t in trades)
    total_slippage = sum(float(t.get("slippage_usdt", 0.0)) for t in trades)
    total_funding = sum(float(t.get("funding_cost_usdt", 0.0)) for t in trades)
    r_values = [float(t["r_multiple"]) for t in trades if t.get("r_multiple") is not None]
    return {
        "total_trades": len(trades),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": round(profit_factor, 3),
        "max_drawdown_pct": round(max_drawdown, 2),
        "expectancy_usdt": round(sum(float(t["net_pnl_usdt"]) for t in trades) / len(trades), 4),
        "ending_balance": round(balance, 2),
        "total_fees_usdt": round(total_fees, 4),
        "total_slippage_usdt": round(total_slippage, 4),
        "total_funding_usdt": round(total_funding, 4),
        "average_r_multiple": round(sum(r_values) / len(r_values), 4) if r_values else 0.0,
    }


def simulate_detailed(
    candles: list[dict[str, Any]],
    *,
    min_rvol: float,
    atr_1m_max_pct: float,
    atr_stop_multiplier: float = 1.5,
    fee_per_side_pct: float = C.BACKTEST_FEE_PER_SIDE_PCT,
    slippage_pct: float = C.BACKTEST_SLIPPAGE_PCT,
    funding_rate_8h_pct: float = C.BACKTEST_FUNDING_RATE_8H_PCT,
    risk_per_trade_pct: float = 1.0,
    starting_balance: float = 10_000.0,
    max_leverage: float = 10.0,
    max_hold_bars: int = 720,
) -> dict[str, Any]:
    """Simulate one parameter set and return metrics plus full trade details."""
    balance = float(starting_balance)
    trades: list[dict[str, Any]] = []
    fee_rate = float(fee_per_side_pct) / 100.0
    slip_rate = float(slippage_pct) / 100.0
    funding_rate = float(funding_rate_8h_pct) / 100.0

    for index in range(260, len(candles) - 1):
        history = candles[max(0, index - 260):index + 1]
        price = float(history[-1]["close"])
        if price <= 0:
            continue
        rsi_value = rsi(history, 14)
        macd_line, macd_signal, macd_hist = macd([float(c["close"]) for c in history])
        fast = ema([float(c["close"]) for c in history], 9)
        slow = ema([float(c["close"]) for c in history], 21)

        atr_15m = atr(aggregate_candles(history, 15), 14)
        atr_1m = atr(history[-15:], 14)
        atr_1m_pct = (atr_1m / price * 100.0) if price > 0 else 999.0
        if atr_15m <= 0 or atr_1m_pct > atr_1m_max_pct:
            continue

        recent_volumes = [float(c["volume"]) for c in history[-21:-1]]
        avg_volume = sum(recent_volumes) / len(recent_volumes) if recent_volumes else 0.0
        rvol = float(history[-1]["volume"]) / avg_volume if avg_volume > 0 else 0.0
        if rvol < min_rvol:
            continue

        if fast > slow and rsi_value <= 70 and macd_hist > 0:
            direction = "LONG"
        elif fast < slow and rsi_value >= 30 and macd_hist < 0:
            direction = "SHORT"
        else:
            continue

        stop = (
            price - atr_stop_multiplier * atr_15m
            if direction == "LONG"
            else price + atr_stop_multiplier * atr_15m
        )
        support, resistance = _nearest_levels(history, price)
        target = resistance if direction == "LONG" else support
        risk = abs(price - stop)
        reward = abs(target - price) if target > 0 else 0.0
        if risk <= 0 or reward / risk < 2.0:
            continue

        entry_raw = float(candles[index + 1]["open"])
        if entry_raw <= 0:
            continue
        entry_time = int(candles[index + 1].get("time", 0))
        risk_distance = abs(entry_raw - stop)
        if risk_distance <= 0:
            continue
        risk_amount = balance * float(risk_per_trade_pct) / 100.0
        position_size = risk_amount / risk_distance
        notional = position_size * entry_raw
        max_notional = balance * float(max_leverage)
        if max_notional > 0 and notional > max_notional:
            position_size = max_notional / entry_raw
            notional = max_notional
        leverage = notional / balance if balance > 0 else 0.0

        exit_raw = 0.0
        exit_reason = "OPEN"
        outcome = "LOSS"
        exit_index = index + 1
        max_favorable_pct = 0.0
        max_adverse_pct = 0.0
        for future_index in range(index + 1, min(len(candles), index + 1 + max_hold_bars)):
            future = candles[future_index]
            high = float(future["high"])
            low = float(future["low"])
            if direction == "LONG":
                favorable = (high - entry_raw) / entry_raw * 100.0
                adverse = (entry_raw - low) / entry_raw * 100.0
            else:
                favorable = (entry_raw - low) / entry_raw * 100.0
                adverse = (high - entry_raw) / entry_raw * 100.0
            max_favorable_pct = max(max_favorable_pct, favorable)
            max_adverse_pct = max(max_adverse_pct, adverse)
            if direction == "LONG":
                if low <= stop:
                    exit_raw = stop
                    exit_reason = "SL_HIT"
                    outcome = "LOSS"
                    exit_index = future_index
                    break
                if high >= target:
                    exit_raw = target
                    exit_reason = "T1_HIT"
                    outcome = "WIN"
                    exit_index = future_index
                    break
            else:
                if high >= stop:
                    exit_raw = stop
                    exit_reason = "SL_HIT"
                    outcome = "LOSS"
                    exit_index = future_index
                    break
                if low <= target:
                    exit_raw = target
                    exit_reason = "T1_HIT"
                    outcome = "WIN"
                    exit_index = future_index
                    break
        if exit_raw <= 0:
            exit_index = min(len(candles) - 1, index + max_hold_bars)
            exit_raw = float(candles[exit_index]["close"])
            exit_reason = "EXPIRED"
        exit_time = int(candles[exit_index].get("time", 0))
        holding_minutes = max(1.0, (exit_time - entry_time) / 60_000.0) if exit_time > entry_time else 1.0

        gross_pnl = (
            (exit_raw - entry_raw) * position_size
            if direction == "LONG"
            else (entry_raw - exit_raw) * position_size
        )
        entry_notional = entry_raw * position_size
        exit_notional = exit_raw * position_size
        entry_fee = entry_notional * fee_rate
        exit_fee = exit_notional * fee_rate
        slippage_cost = (entry_notional + exit_notional) * slip_rate
        funding_cost = entry_notional * funding_rate * (holding_minutes / 480.0)
        net_pnl = gross_pnl - entry_fee - exit_fee - slippage_cost - funding_cost
        outcome = "WIN" if net_pnl > 0 else "LOSS"
        risk_usdt = max(risk_distance * position_size, 1e-9)
        trade = {
            "entry_time": entry_time,
            "exit_time": exit_time,
            "direction": direction,
            "entry_price": entry_raw,
            "exit_price": exit_raw,
            "entry_fill_price": entry_raw * (1 + slip_rate if direction == "LONG" else 1 - slip_rate),
            "exit_fill_price": exit_raw * (1 - slip_rate if direction == "LONG" else 1 + slip_rate),
            "stop_loss": stop,
            "target_1": target,
            "target_2": target,
            "position_size_usdt": entry_notional,
            "position_size_qty": position_size,
            "leverage": round(leverage, 3),
            "risk_reward": round(reward / risk, 4),
            "entry_fee_usdt": entry_fee,
            "exit_fee_usdt": exit_fee,
            "slippage_usdt": slippage_cost,
            "funding_cost_usdt": funding_cost,
            "gross_pnl_usdt": gross_pnl,
            "net_pnl_usdt": net_pnl,
            "pnl_pct": net_pnl / entry_notional * 100.0 if entry_notional else 0.0,
            "r_multiple": net_pnl / risk_usdt,
            "outcome": outcome,
            "exit_reason": exit_reason,
            "duration_minutes": round(holding_minutes, 2),
            "max_favorable_excursion_pct": round(max_favorable_pct, 4),
            "max_adverse_excursion_pct": round(max_adverse_pct, 4),
            "regime": classify_regime(history),
        }
        trades.append(trade)
        balance += net_pnl
        if balance <= 0:
            break

    metrics = _aggregate_trades(trades, starting_balance)
    return {**metrics, "trades": trades}


def simulate(
    candles: list[dict[str, Any]],
    *,
    min_rvol: float,
    atr_1m_max_pct: float,
    atr_stop_multiplier: float = 1.5,
    **cost_kwargs: Any,
) -> dict[str, Any]:
    detailed = simulate_detailed(
        candles,
        min_rvol=min_rvol,
        atr_1m_max_pct=atr_1m_max_pct,
        atr_stop_multiplier=atr_stop_multiplier,
        **cost_kwargs,
    )
    detailed.pop("trades", None)
    return detailed


def run_grid(
    candles: list[dict[str, Any]],
    *,
    grid: list[tuple[float, float, float]] | None = None,
    **cost_kwargs: Any,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    combinations = grid or [
        (min_rvol, atr_1m_max_pct, atr_stop_multiplier)
        for min_rvol in (0.5, 1.0, 1.5, 2.0)
        for atr_1m_max_pct in (1.0, 1.5, 2.0, 3.0)
        for atr_stop_multiplier in (1.25, 1.5, 1.75)
    ]
    for min_rvol, atr_1m_max_pct, atr_stop_multiplier in combinations:
        metrics = simulate(
            candles,
            min_rvol=min_rvol,
            atr_1m_max_pct=atr_1m_max_pct,
            atr_stop_multiplier=atr_stop_multiplier,
            **cost_kwargs,
        )
        results.append({
            "min_rvol": min_rvol,
            "atr_1m_max_pct": atr_1m_max_pct,
            "atr_stop_multiplier": atr_stop_multiplier,
            **metrics,
        })

    results.sort(
        key=lambda row: (
            int(row["total_trades"]) >= C.BACKTEST_MIN_TRADES,
            float(row["profit_factor"]),
            float(row["win_rate_pct"]),
            -float(row["max_drawdown_pct"]),
        ),
        reverse=True,
    )
    return results


# --------------------------------------------------------------------------- #
# Out-of-sample and regime validation
# --------------------------------------------------------------------------- #
def split_in_out_sample(
    candles: list[dict[str, Any]],
    split_ratio: float = C.BACKTEST_OOS_SPLIT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if len(candles) < 300:
        cut = max(1, int(len(candles) * split_ratio))
        return candles[:cut], candles[cut:]
    cut = int(len(candles) * float(split_ratio))
    # Keep enough candles for the out-of-sample strategy warm-up window.
    min_test = 300
    cut = min(cut, len(candles) - min_test)
    cut = max(262, cut)
    return candles[:cut], candles[cut:]


def _params_from_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "min_rvol": candidate["min_rvol"],
        "atr_1m_max_pct": candidate["atr_1m_max_pct"],
        "atr_stop_multiplier": candidate.get("atr_stop_multiplier", 1.5),
    }


def evaluate_oos(
    candles: list[dict[str, Any]],
    candidate: dict[str, Any],
    *,
    split_ratio: float = C.BACKTEST_OOS_SPLIT,
    **cost_kwargs: Any,
) -> dict[str, Any]:
    _train, test = split_in_out_sample(candles, split_ratio)
    params = _params_from_candidate(candidate)
    return simulate(test, **params, **cost_kwargs)


def evaluate_regimes(
    candles: list[dict[str, Any]],
    candidate: dict[str, Any],
    **cost_kwargs: Any,
) -> dict[str, dict[str, Any]]:
    params = _params_from_candidate(candidate)
    detailed = simulate_detailed(candles, **params, **cost_kwargs)
    grouped: dict[str, list[dict[str, Any]]] = {"trending": [], "sideways": []}
    for trade in detailed.get("trades", []):
        regime = trade.get("regime", "unknown")
        if regime in grouped:
            grouped[regime].append(trade)
    return {name: _aggregate_trades(trades) for name, trades in grouped.items()}


def run_walk_forward(
    candles: list[dict[str, Any]],
    *,
    split_ratio: float = C.BACKTEST_OOS_SPLIT,
    grid: list[tuple[float, float, float]] | None = None,
    **cost_kwargs: Any,
) -> dict[str, Any]:
    """Select parameters in-sample, evaluate out-of-sample and by regime."""
    from backtester.validate import qualify

    train, _test = split_in_out_sample(candles, split_ratio)
    train_results = run_grid(train, grid=grid, **cost_kwargs)
    best = train_results[0] if train_results else {
        "min_rvol": 1.0, "atr_1m_max_pct": 1.5, "atr_stop_multiplier": 1.5,
        **_empty_metrics(),
    }
    oos = evaluate_oos(candles, best, split_ratio=split_ratio, **cost_kwargs)
    regimes = evaluate_regimes(candles, best, **cost_kwargs)
    candidate = {**best, "out_of_sample": oos, "regimes": regimes}
    qualified, reasons = qualify(candidate)
    candidate["qualified"] = qualified
    candidate["reasons"] = reasons
    return {
        "in_sample": best,
        "out_of_sample": oos,
        "regimes": regimes,
        "candidate": candidate,
        "qualified": qualified,
        "reasons": reasons,
    }


__all__ = [
    "classify_regime",
    "evaluate_oos",
    "evaluate_regimes",
    "run_grid",
    "run_walk_forward",
    "simulate",
    "simulate_detailed",
    "split_in_out_sample",
]
