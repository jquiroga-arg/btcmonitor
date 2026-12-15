"""Lógica de alertas. Todo recibe el timestamp desde afuera (sin reloj interno),
así el monitor real, la simulación y los tests usan exactamente el mismo código."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field

from .config import Config, MoveRule

log = logging.getLogger(__name__)


@dataclass
class Alert:
    kind: str  # "threshold" | "move"
    key: str  # clave de cooldown, p.ej. "threshold", "move_5m_down"
    ts: float
    price: float
    data: dict = field(default_factory=dict)


class ThresholdAlert:
    """Cruce hacia abajo de un umbral con histéresis."""

    def __init__(self, threshold: float, rearm: float):
        self.threshold = threshold
        self.rearm = rearm
        self.armed: bool | None = None  # None = todavía sin precio

    def update(self, ts: float, price: float) -> Alert | None:
        if self.armed is None:
            # El primer precio fija el estado: si ya está abajo no alertamos al arrancar.
            self.armed = price >= self.threshold
            if not self.armed:
                log.info(
                    "Precio inicial %.2f bajo el umbral %.2f: alerta desarmada hasta superar %.2f",
                    price, self.threshold, self.rearm,
                )
            return None

        if self.armed and price < self.threshold:
            self.armed = False
            return Alert(
                kind="threshold",
                key="threshold",
                ts=ts,
                price=price,
                data={"threshold": self.threshold, "rearm": self.rearm},
            )

        if not self.armed and price > self.rearm:
            self.armed = True
            log.info("Alerta de umbral rearmada (precio %.2f > %.2f)", price, self.rearm)
        return None


class MoveDetector:
    """Detecta subidas/bajadas mayores a rule.pct dentro de una ventana deslizante.

    Compara el precio actual contra el máximo (bajada) y el mínimo (subida) de la
    ventana. Tras detectar un movimiento, reinicia la ventana para no volver a
    alertar el mismo movimiento.
    """

    def __init__(self, rule: MoveRule):
        self.rule = rule
        self.points: deque[tuple[float, float]] = deque()

    def update(self, ts: float, price: float) -> Alert | None:
        self.points.append((ts, price))
        cutoff = ts - self.rule.window_seconds
        while self.points and self.points[0][0] < cutoff:
            self.points.popleft()

        # reversed(): ante empates (mesetas) tomar el extremo más reciente, así la
        # duración informada es la del movimiento y no la de toda la ventana.
        hi_ts, hi = max(reversed(self.points), key=lambda p: p[1])
        lo_ts, lo = min(reversed(self.points), key=lambda p: p[1])
        drop = (price - hi) / hi * 100
        rise = (price - lo) / lo * 100

        candidates = []
        if drop <= -self.rule.pct:
            candidates.append(("down", drop, hi_ts, hi))
        if rise >= self.rule.pct:
            candidates.append(("up", rise, lo_ts, lo))
        if not candidates:
            return None

        direction, change, start_ts, start_price = max(candidates, key=lambda c: abs(c[1]))
        self.points.clear()
        self.points.append((ts, price))
        return Alert(
            kind="move",
            key=f"move_{self.rule.label}_{direction}",
            ts=ts,
            price=price,
            data={
                "direction": direction,
                "change_pct": change,
                "start_price": start_price,
                "start_ts": start_ts,
                "end_price": price,
                "window_label": self.rule.label,
                "rule_pct": self.rule.pct,
            },
        )


class Cooldown:
    def __init__(self, seconds: float):
        self.seconds = seconds
        self.last: dict[str, float] = {}

    def allow(self, key: str, ts: float) -> bool:
        last = self.last.get(key)
        if last is not None and ts - last < self.seconds:
            return False
        self.last[key] = ts
        return True


class AlertEngine:
    def __init__(self, cfg: Config):
        self.threshold = ThresholdAlert(cfg.price_threshold, cfg.price_rearm)
        self.detectors = [MoveDetector(rule) for rule in cfg.move_rules]
        self.cooldown = Cooldown(cfg.cooldown_seconds)
        self.sent: list[Alert] = []
        self.suppressed: list[Alert] = []

    def process(self, ts: float, price: float) -> list[Alert]:
        raw = [self.threshold.update(ts, price)]
        raw += [d.update(ts, price) for d in self.detectors]

        out = []
        for alert in filter(None, raw):
            if self.cooldown.allow(alert.key, ts):
                extra = (
                    f" ({alert.data['change_pct']:+.2f}% desde {alert.data['start_price']:.2f})"
                    if alert.kind == "move" else ""
                )
                log.info("ALERTA %s a %.2f%s", alert.key, price, extra)
                self.sent.append(alert)
                out.append(alert)
            else:
                log.info("Alerta %s suprimida por cooldown (precio %.2f)", alert.key, price)
                self.suppressed.append(alert)
        return out


class OutageTracker:
    """Detecta cuándo pasan más de `threshold` segundos sin datos de precio."""

    def __init__(self, threshold: float, now: float):
        self.threshold = threshold
        self.last_data = now
        self.alerted = False

    def on_data(self, now: float) -> float | None:
        """Registra un dato. Si veníamos de una caída ya avisada, devuelve su duración."""
        duration = now - self.last_data
        recovered = duration if self.alerted else None
        self.last_data = now
        self.alerted = False
        return recovered

    def check(self, now: float) -> float | None:
        """Devuelve el instante del último dato si la caída acaba de superar el umbral."""
        if not self.alerted and now - self.last_data > self.threshold:
            self.alerted = True
            return self.last_data
        return None
