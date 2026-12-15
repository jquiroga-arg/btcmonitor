"""Carga y validación de la configuración desde variables de entorno / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(ValueError):
    """Configuración inválida o incompleta."""


@dataclass(frozen=True)
class MoveRule:
    pct: float
    window_seconds: int

    @property
    def label(self) -> str:
        s = self.window_seconds
        if s % 3600 == 0:
            return f"{s // 3600}h"
        if s % 60 == 0:
            return f"{s // 60}m"
        return f"{s}s"


@dataclass(frozen=True)
class Config:
    telegram_token: str
    telegram_chat_id: str
    symbol: str
    ws_base: str
    price_threshold: float
    price_rearm: float
    move_rules: tuple[MoveRule, ...]
    cooldown_seconds: int
    outage_alert_seconds: int
    stale_timeout_seconds: int
    log_level: str
    log_file: str

    @property
    def ws_url(self) -> str:
        return f"{self.ws_base.rstrip('/')}/{self.symbol.lower()}@miniTicker"

    @property
    def asset(self) -> str:
        for quote in ("USDT", "USDC", "BUSD", "FDUSD", "USD"):
            if self.symbol.upper().endswith(quote) and len(self.symbol) > len(quote):
                return self.symbol.upper()[: -len(quote)]
        return self.symbol.upper()

    def require_telegram(self) -> None:
        missing = [
            name
            for name, value in (
                ("TELEGRAM_BOT_TOKEN", self.telegram_token),
                ("TELEGRAM_CHAT_ID", self.telegram_chat_id),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                f"Faltan variables en .env: {', '.join(missing)} (ver .env.example)"
            )


def parse_move_rules(raw: str) -> tuple[MoveRule, ...]:
    rules = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            pct_s, win_s = chunk.split(":")
            rule = MoveRule(pct=float(pct_s), window_seconds=int(win_s))
        except ValueError as exc:
            raise ConfigError(
                f"MOVE_RULES inválido en '{chunk}': formato esperado porcentaje:segundos"
            ) from exc
        if rule.pct <= 0 or rule.window_seconds <= 0:
            raise ConfigError(f"MOVE_RULES: valores deben ser positivos ('{chunk}')")
        rules.append(rule)
    return tuple(sorted(rules, key=lambda r: r.window_seconds))


def _get(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def _num(name: str, default: str, cast):
    raw = _get(name, default)
    try:
        return cast(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser numérico (valor actual: '{raw}')") from exc


def load_config() -> Config:
    # override=False: las variables ya presentes en el entorno (p.ej. env_file de
    # Docker Compose) tienen prioridad sobre el .env.
    load_dotenv(override=False)

    cfg = Config(
        telegram_token=_get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=_get("TELEGRAM_CHAT_ID", ""),
        symbol=_get("SYMBOL", "BTCUSDT").upper(),
        ws_base=_get("BINANCE_WS_BASE", "wss://stream.binance.com:9443/ws"),
        price_threshold=_num("PRICE_THRESHOLD", "43000", float),
        price_rearm=_num("PRICE_REARM", "43500", float),
        move_rules=parse_move_rules(_get("MOVE_RULES", "1.5:300,3:3600")),
        cooldown_seconds=_num("COOLDOWN_SECONDS", "900", int),
        outage_alert_seconds=_num("OUTAGE_ALERT_SECONDS", "120", int),
        stale_timeout_seconds=_num("STALE_TIMEOUT_SECONDS", "30", int),
        log_level=_get("LOG_LEVEL", "INFO").upper(),
        log_file=_get("LOG_FILE", "logs/btc_monitor.log"),
    )

    if cfg.price_rearm <= cfg.price_threshold:
        raise ConfigError("PRICE_REARM debe ser mayor que PRICE_THRESHOLD")
    if cfg.cooldown_seconds < 0:
        raise ConfigError("COOLDOWN_SECONDS no puede ser negativo")
    if cfg.outage_alert_seconds <= 0 or cfg.stale_timeout_seconds <= 0:
        raise ConfigError("OUTAGE_ALERT_SECONDS y STALE_TIMEOUT_SECONDS deben ser > 0")
    return cfg
