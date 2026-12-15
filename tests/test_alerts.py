import pytest

from btc_monitor.alerts import AlertEngine, Cooldown, MoveDetector, OutageTracker, ThresholdAlert
from btc_monitor.config import Config, ConfigError, MoveRule, parse_move_rules


def make_cfg(**over):
    base = dict(
        telegram_token="x", telegram_chat_id="y", symbol="BTCUSDT",
        ws_base="wss://example/ws", price_threshold=45000, price_rearm=45500,
        move_rules=(MoveRule(1.5, 300), MoveRule(3, 3600)), cooldown_seconds=900,
        outage_alert_seconds=120, stale_timeout_seconds=30, log_level="INFO", log_file="",
    )
    base.update(over)
    return Config(**base)


# --- Umbral con histéresis ---

def test_threshold_fires_once_and_rearms():
    th = ThresholdAlert(45000, 45500)
    assert th.update(0, 46000) is None
    assert th.update(1, 44990).key == "threshold"
    assert th.update(2, 45200) is None  # rebote sin rearmar
    assert th.update(3, 44900) is None  # no repite
    assert th.update(4, 45501) is None  # rearma
    assert th.update(5, 44999) is not None


def test_threshold_starting_below_does_not_alert():
    th = ThresholdAlert(45000, 45500)
    assert th.update(0, 44000) is None
    assert th.update(1, 43000) is None
    assert th.update(2, 45600) is None
    assert th.update(3, 44000) is not None


# --- Movimientos bruscos ---

def test_move_down_detected_with_details():
    det = MoveDetector(MoveRule(1.5, 300))
    det.update(0, 46000)
    assert det.update(100, 45500) is None  # -1,09%
    alert = det.update(200, 45300)  # -1,52%
    assert alert.key == "move_5m_down"
    assert alert.data["start_price"] == 46000
    assert alert.data["end_price"] == 45300
    assert alert.data["change_pct"] == pytest.approx(-1.5217, abs=1e-3)


def test_move_up_detected():
    det = MoveDetector(MoveRule(3, 3600))
    det.update(0, 40000)
    assert det.update(3000, 41300).key == "move_1h_up"


def test_move_outside_window_ignored():
    det = MoveDetector(MoveRule(1.5, 300))
    det.update(0, 46000)
    assert det.update(301, 45000) is None  # el 46000 ya salió de la ventana


def test_move_window_reset_after_alert():
    det = MoveDetector(MoveRule(1.5, 300))
    det.update(0, 46000)
    assert det.update(10, 45000) is not None
    assert det.update(20, 44900) is None  # mismo movimiento, no re-alerta


# --- Cooldown ---

def test_cooldown_per_key():
    cd = Cooldown(900)
    assert cd.allow("a", 0)
    assert not cd.allow("a", 899)
    assert cd.allow("b", 899)
    assert cd.allow("a", 900)


def test_engine_suppresses_within_cooldown():
    eng = AlertEngine(make_cfg(move_rules=()))
    eng.process(0, 46000)
    assert len(eng.process(10, 44900)) == 1
    eng.process(20, 45600)  # rearma
    assert eng.process(30, 44900) == []  # suprimida
    assert len(eng.suppressed) == 1
    eng.process(40, 45600)
    assert len(eng.process(1000, 44900)) == 1  # cooldown vencido


# --- Caída de conexión ---

def test_outage_tracker():
    ot = OutageTracker(120, now=0)
    assert ot.check(100) is None
    assert ot.check(121) == 0
    assert ot.check(200) is None  # solo una vez
    assert ot.on_data(250) == 250
    assert ot.on_data(260) is None


def test_short_outage_no_recovery_message():
    ot = OutageTracker(120, now=0)
    assert ot.on_data(60) is None


# --- Config ---

def test_parse_move_rules():
    rules = parse_move_rules("3:3600, 1.5:300")
    assert [r.label for r in rules] == ["5m", "1h"]
    with pytest.raises(ConfigError):
        parse_move_rules("1.5-300")


def test_move_duration_uses_latest_extreme():
    det = MoveDetector(MoveRule(1.5, 300))
    for t in range(0, 200, 10):
        det.update(t, 46000)  # meseta
    alert = det.update(250, 45000)
    assert alert.data["start_ts"] == 190
