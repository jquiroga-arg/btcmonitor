"""Modo simulación: precios falsos con reloj simulado que disparan cada tipo de
alerta usando el mismo AlertEngine que el monitor real. Corre en segundos."""

from __future__ import annotations

import logging
import time
from collections import Counter
from dataclasses import dataclass

from .alerts import AlertEngine, OutageTracker
from .config import Config, MoveRule
from .messages import fmt_duration, format_alert, format_outage, format_recovered
from .telegram import TelegramNotifier

log = logging.getLogger(__name__)

STEP = 10  # segundos simulados entre precios
PREFIX = "🧪 <b>[SIMULACIÓN]</b>\n"


@dataclass
class Event:
    t: float
    price: float | None  # None = sin datos (caída de conexión)
    phase: str | None = None


class Scenario:
    def __init__(self, start_price: float):
        self.t = 0.0
        self.price = start_price
        self.events: list[Event] = []

    def phase(self, name: str) -> None:
        self.events.append(Event(self.t, None, phase=name))

    def ramp(self, target: float, seconds: float) -> None:
        n = max(1, round(seconds / STEP))
        start = self.price
        for i in range(1, n + 1):
            self.t += STEP
            self.events.append(Event(self.t, start + (target - start) * i / n))
        self.price = target

    def hold(self, seconds: float) -> None:
        self.ramp(self.price, seconds)

    def gap(self, seconds: float) -> None:
        for _ in range(max(1, round(seconds / STEP))):
            self.t += STEP
            self.events.append(Event(self.t, None))


def _move_duration(rule: MoveRule, amount: float, rules: tuple[MoveRule, ...]) -> float:
    """Duración para mover `amount`% disparando `rule` sin disparar reglas más cortas."""
    dur = 0.5 * rule.window_seconds
    for other in rules:
        if other.window_seconds < rule.window_seconds:
            dur = max(dur, amount / (0.7 * other.pct) * other.window_seconds)
    return max(STEP, min(dur, 0.95 * rule.window_seconds))


def _slow_duration(amount: float, rules: tuple[MoveRule, ...]) -> float:
    """Duración para mover `amount`% sin disparar ninguna regla de movimiento."""
    return max([STEP] + [amount / (0.5 * r.pct) * r.window_seconds for r in rules])


def build_scenario(cfg: Config) -> Scenario:
    T, R = cfg.price_threshold, cfg.price_rearm
    rules = cfg.move_rules
    hold_w = max([r.window_seconds for r in rules], default=300) + STEP
    base = max(T * 1.05, R * 1.03)

    sc = Scenario(base)
    sc.phase("Precalentamiento: precio estable")
    sc.hold(hold_w)

    for rule in rules:
        amount = rule.pct + 0.4
        dur = _move_duration(rule, amount, rules)
        sc.phase(f"Caída de {amount:.1f}% en {fmt_duration(dur)} (regla {rule.label})")
        sc.ramp(base * (1 - amount / 100), dur)
        sc.hold(hold_w)
        sc.phase(f"Subida de vuelta en {fmt_duration(dur)} (regla {rule.label})")
        sc.ramp(base, dur)
        sc.hold(hold_w)

    sc.phase("Bajada lenta hasta cerca del umbral (no debe alertar)")
    sc.ramp(T * 1.004, _slow_duration((base / (T * 1.004) - 1) * 100, rules))
    sc.hold(hold_w)

    sc.phase("Cruce del umbral hacia abajo (debe alertar)")
    sc.ramp(T * 0.997, 60)
    sc.phase("Rebote sin llegar al rearme y nuevo cruce (histéresis: no debe repetir)")
    sc.ramp((T + R) / 2, 60)
    sc.ramp(T * 0.997, 60)
    sc.phase("Subida por encima del rearme (se rearma)")
    sc.ramp(R * 1.002, 360)
    sc.phase("Nuevo cruce dentro del cooldown (debe suprimirse)")
    sc.ramp(T * 0.997, 360)
    sc.hold(120)

    sc.phase(f"Caída de conexión de {fmt_duration(cfg.outage_alert_seconds + 60)}")
    sc.gap(cfg.outage_alert_seconds + 60)
    sc.phase("Conexión restablecida")
    sc.hold(60)
    return sc


async def run_simulation(cfg: Config, dry_run: bool) -> int:
    notifier = TelegramNotifier(
        cfg.telegram_token, cfg.telegram_chat_id, dry_run=dry_run, prefix=PREFIX
    )
    await notifier.start()

    scenario = build_scenario(cfg)
    t0 = time.time() - scenario.t  # que la simulación "termine" ahora
    engine = AlertEngine(cfg)
    outage = OutageTracker(cfg.outage_alert_seconds, t0)
    events_seen: Counter[str] = Counter()

    log.info("Simulación: %d pasos, %s de tiempo simulado", len(scenario.events), fmt_duration(scenario.t))
    try:
        for ev in scenario.events:
            now = t0 + ev.t
            if ev.phase:
                log.info("── %s", ev.phase)
                continue
            if ev.price is None:
                last = outage.check(now)
                if last is not None:
                    events_seen["outage"] += 1
                    log.info("Caída de conexión detectada")
                    notifier.enqueue(format_outage(last, now))
                continue
            down_for = outage.on_data(now)
            if down_for is not None:
                events_seen["recovered"] += 1
                log.info("Conexión restablecida tras %s", fmt_duration(down_for))
                notifier.enqueue(format_recovered(down_for, ev.price, cfg))
            log.debug("precio %.2f", ev.price)
            for alert in engine.process(now, ev.price):
                notifier.enqueue(format_alert(alert, cfg))
    finally:
        await notifier.close(timeout=120)

    sent = Counter(a.key for a in engine.sent)
    suppressed = Counter(a.key for a in engine.suppressed)
    expected = [(f"move_{r.label}_{d}", sent) for r in cfg.move_rules for d in ("down", "up")]
    expected += [("threshold", sent)]
    checks = [(f"alerta {key}", counter[key] >= 1) for key, counter in expected]
    checks += [
        ("umbral no repetido bajo histéresis", sent["threshold"] == 1),
        ("umbral suprimido por cooldown", suppressed["threshold"] >= 1),
        ("aviso de caída de conexión", events_seen["outage"] == 1),
        ("aviso de reconexión", events_seen["recovered"] == 1),
    ]

    log.info("Resumen: enviadas=%s suprimidas=%s", dict(sent), dict(suppressed))
    for name, ok in checks:
        log.info("  %s %s", "✔" if ok else "✘", name)
    all_ok = all(ok for _, ok in checks)
    if not all_ok:
        log.warning("Algunas alertas esperadas no se dispararon con la configuración actual")
    return 0 if all_ok else 1
