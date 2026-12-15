from btc_monitor.alerts import AlertEngine
from btc_monitor.simulate import build_scenario
from tests.test_alerts import make_cfg


def test_default_scenario_triggers_every_alert_type():
    cfg = make_cfg()
    engine = AlertEngine(cfg)
    for ev in build_scenario(cfg).events:
        if ev.price is not None:
            engine.process(ev.t, ev.price)
    sent = sorted(a.key for a in engine.sent)
    assert sent == sorted([
        "move_5m_down", "move_5m_up", "move_1h_down", "move_1h_up", "threshold",
    ])
    assert [a.key for a in engine.suppressed] == ["threshold"]
