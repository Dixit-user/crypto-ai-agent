"""Locked-idea behaviour: scalps stay on the board for their holding window."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.opportunity_tracker import lock_ideas

BASE = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def idea(symbol: str = "AAAUSDT", direction: str = "LONG", **overrides) -> dict:
    item = {
        "symbol": symbol,
        "token": symbol.removesuffix("USDT"),
        "direction": direction,
        "horizon": "SCALP",
        "holding_time": "3 - 15 minutes",
        "grade": "STRONG",
        "confidence": 75,
        "entry": 100.0,
        "stop_loss": 99.0 if direction == "LONG" else 101.0,
        "target_1": 102.0 if direction == "LONG" else 98.0,
        "target_2": 103.0 if direction == "LONG" else 97.0,
        "last_price": 100.0,
    }
    item.update(overrides)
    return item


def test_new_ideas_are_locked_for_their_holding_window():
    display, state = lock_ideas([idea()], {}, at=BASE)

    assert len(display) == 1
    assert display[0]["locked"] is True
    assert display[0]["status"] == "ACTIVE"
    assert display[0]["valid_until"]
    assert state["ideas"][0]["symbol"] == "AAAUSDT"


def test_repeat_scans_keep_the_original_plan():
    _, state = lock_ideas([idea()], {}, at=BASE)
    revised = idea(entry=200.0, confidence=95, last_price=100.5)

    display, _ = lock_ideas([revised], state, at=BASE + timedelta(minutes=5))

    assert display[0]["entry"] == 100.0
    assert display[0]["confidence"] == 75
    assert display[0]["age_minutes"] == 5.0


def test_scalp_expires_after_fifteen_minutes():
    _, state = lock_ideas([idea()], {}, at=BASE)

    display, _ = lock_ideas([], state, at=BASE + timedelta(minutes=16))

    assert display == []


def test_intraday_idea_survives_a_hundred_minutes():
    _, state = lock_ideas([idea(horizon="INTRADAY")], {}, at=BASE)

    display, _ = lock_ideas([], state, at=BASE + timedelta(minutes=100))

    assert len(display) == 1


def test_stop_hit_removes_the_idea():
    _, state = lock_ideas([idea()], {}, at=BASE)

    display, _ = lock_ideas([idea(last_price=98.0)], state, at=BASE + timedelta(minutes=3))

    assert display == []


def test_target_one_keeps_the_runner_and_moves_stop_to_entry():
    _, state = lock_ideas([idea()], {}, at=BASE)

    display, _ = lock_ideas([idea(last_price=102.5)], state, at=BASE + timedelta(minutes=6))

    assert len(display) == 1
    assert display[0]["status"] == "T1_HIT"
    assert display[0]["stop_loss"] == display[0]["entry"]
    assert "stop 100" in display[0]["summary"]


def test_locked_idea_chart_follows_its_entry_timeframe():
    stored = idea(entry_timeframe="15m", chart_interval="1h")

    display, _ = lock_ideas([stored], {}, at=BASE)

    assert display[0]["chart_interval"] == "15m"


def test_locked_idea_tells_a_beginner_not_to_chase():
    base = idea(entry_zone={"min": 99.8, "max": 100.2})
    _, state = lock_ideas([base], {}, at=BASE)

    past, _ = lock_ideas([idea(last_price=101.5, entry_zone={"min": 99.8, "max": 100.2})],
                         state, at=BASE + timedelta(minutes=2))
    assert "Do not chase" in past[0]["action_advice"]

    inside, _ = lock_ideas([idea(last_price=100.0, entry_zone={"min": 99.8, "max": 100.2})],
                           state, at=BASE + timedelta(minutes=2))
    assert "inside the entry zone" in inside[0]["action_advice"]

    before, _ = lock_ideas([idea(last_price=99.5, entry_zone={"min": 99.8, "max": 100.2})],
                           state, at=BASE + timedelta(minutes=2))
    assert "has not reached the entry zone" in before[0]["action_advice"]


def test_late_locked_idea_warns_before_zone_advice():
    base = idea(entry_zone={"min": 99.8, "max": 100.2})
    _, state = lock_ideas([base], {}, at=BASE)

    display, _ = lock_ideas(
        [idea(last_price=100.0, late_entry=True, entry_zone={"min": 99.8, "max": 100.2})],
        state, at=BASE + timedelta(minutes=2),
    )

    assert "do not chase" in display[0]["action_advice"].lower()
    assert display[0]["late_entry"] is True


def test_live_price_is_checked_even_when_idea_left_the_ranking():
    _, state = lock_ideas([idea()], {}, at=BASE)

    display, _ = lock_ideas([], state, at=BASE + timedelta(minutes=3),
                            prices={"AAAUSDT": 98.0})

    assert display == []


def test_locked_advice_names_the_symbol_and_how_far_price_moved():
    base = idea(
        symbol="LINKUSDT", direction="SHORT", entry=7.337, stop_loss=7.361,
        target_1=7.10, target_2=6.90, entry_zone={"min": 7.31, "max": 7.337},
    )
    _, state = lock_ideas([base], {}, at=BASE)

    display, _ = lock_ideas(
        [idea(symbol="LINKUSDT", direction="SHORT", entry=7.337, stop_loss=7.361,
              target_1=7.10, target_2=6.90,
              entry_zone={"min": 7.31, "max": 7.337}, last_price=7.20)],
        state, at=BASE + timedelta(minutes=2),
    )

    advice = display[0]["action_advice"]
    assert advice.startswith("LINK:")
    assert "%" in advice
    assert "Expected hold" in advice
    assert "Do not chase" in advice


def test_locked_advice_does_not_call_a_tiny_drift_a_chase():
    base = idea(
        symbol="LINKUSDT", direction="SHORT", entry=7.337, stop_loss=7.361,
        target_1=7.289, target_2=7.265, entry_zone={"min": 7.31, "max": 7.337},
    )
    _, state = lock_ideas([base], {}, at=BASE)

    display, _ = lock_ideas(
        [idea(symbol="LINKUSDT", direction="SHORT", entry=7.337, stop_loss=7.361,
              target_1=7.289, target_2=7.265,
              entry_zone={"min": 7.31, "max": 7.337}, last_price=7.309)],
        state, at=BASE + timedelta(minutes=2),
    )

    advice = display[0]["action_advice"]
    assert "normal noise" in advice
    assert "Do not chase" not in advice


def test_tracker_ranks_a_fresh_setup_above_an_extended_one():
    late = idea(symbol="AAAUSDT", confidence=90, late_entry=True)
    fresh = idea(symbol="BBBUSDT", confidence=70, late_entry=False)

    display, _ = lock_ideas([late, fresh], {}, at=BASE)

    assert display[0]["symbol"] == "BBBUSDT"
    assert display[0]["rank"] == 1
    assert display[1]["symbol"] == "AAAUSDT"
    assert "extended" in display[1]["rank_note"]


def test_tracker_explains_why_a_higher_confidence_watch_sits_below():
    strong = idea(symbol="AAAUSDT", grade="STRONG", confidence=70)
    watch = idea(symbol="BBBUSDT", grade="EARLY", confidence=77)

    display, _ = lock_ideas([strong, watch], {}, at=BASE)

    assert display[0]["symbol"] == "AAAUSDT"
    assert display[1]["symbol"] == "BBBUSDT"
    assert "grade comes first" in display[1]["rank_note"]


def test_direction_flip_replaces_the_locked_idea():
    _, state = lock_ideas([idea()], {}, at=BASE)

    flipped = idea(direction="SHORT", return_5m_pct=-0.5, return_15m_pct=-0.4)
    display, _ = lock_ideas([flipped], state, at=BASE + timedelta(minutes=4))

    assert display[0]["direction"] == "SHORT"


def test_confidence_label_matches_the_frozen_score():
    _, state = lock_ideas([idea(confidence=75)], {}, at=BASE)

    display, _ = lock_ideas([idea(confidence=55)], state, at=BASE + timedelta(minutes=2))

    assert display[0]["confidence"] == 75
    assert display[0]["confidence_label"] == "Good"


def test_confirmed_pattern_flip_changes_a_locked_side_even_when_confidence_is_low():
    _, state = lock_ideas([idea(direction="SHORT")], {}, at=BASE)

    flipped = idea(direction="LONG", grade="EARLY", confidence=60,
                   pattern_flip=True, pattern_confirmation="confirmed")
    display, _ = lock_ideas([flipped], state, at=BASE + timedelta(minutes=2))

    assert display[0]["direction"] == "LONG"


def test_noisy_direction_flip_keeps_the_locked_plan_stable():
    _, state = lock_ideas([idea()], {}, at=BASE)

    noisy = idea(direction="SHORT", confidence=60,
                 return_5m_pct=-0.02, return_15m_pct=0.01)
    display, _ = lock_ideas([noisy], state, at=BASE + timedelta(minutes=4))

    assert display[0]["direction"] == "LONG"
    assert display[0]["entry"] == 100.0


def test_stale_plan_is_replaced_by_the_live_price():
    _, state = lock_ideas([idea()], {}, at=BASE)
    fresh = idea(entry=1470.0, stop_loss=1460.0, target_1=1490.0,
                 target_2=1500.0, last_price=1470.0)

    display, _ = lock_ideas([fresh], state, at=BASE + timedelta(minutes=2))

    assert len(display) == 1
    assert display[0]["entry"] == 1470.0
    assert display[0]["locked_at"] == (BASE + timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
