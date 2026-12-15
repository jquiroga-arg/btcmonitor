"""Feed de precios desde el WebSocket público de Binance (miniTicker)."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Callable

import websockets

from .alerts import OutageTracker

log = logging.getLogger(__name__)

PriceHandler = Callable[[float, float], None]
OutageHandler = Callable[[float, float], None]  # (último dato ts, ahora)
RecoveredHandler = Callable[[float, float], None]  # (duración, precio)

BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
WATCHDOG_INTERVAL = 5.0


class BinanceFeed:
    def __init__(
        self,
        url: str,
        on_price: PriceHandler,
        on_outage: OutageHandler,
        on_recovered: RecoveredHandler,
        *,
        outage_seconds: float,
        stale_seconds: float,
    ):
        self.url = url
        self.on_price = on_price
        self.on_outage = on_outage
        self.on_recovered = on_recovered
        self.stale_seconds = stale_seconds
        self.outage = OutageTracker(outage_seconds, time.time())

    async def run(self) -> None:
        watchdog = asyncio.create_task(self._watchdog(), name="outage-watchdog")
        try:
            await self._connect_loop()
        finally:
            watchdog.cancel()

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(WATCHDOG_INTERVAL)
            now = time.time()
            last = self.outage.check(now)
            if last is not None:
                log.error("Sin datos de Binance desde hace %.0fs", now - last)
                self.on_outage(last, now)

    async def _connect_loop(self) -> None:
        backoff = BACKOFF_START
        while True:
            try:
                log.info("Conectando a %s", self.url)
                async with websockets.connect(
                    self.url, open_timeout=15, ping_interval=20, ping_timeout=20, close_timeout=2
                ) as ws:
                    log.info("Conectado a Binance")
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=self.stale_seconds)
                        price = self._parse(raw)
                        if price is None:
                            continue
                        backoff = BACKOFF_START
                        now = time.time()
                        down_for = self.outage.on_data(now)
                        if down_for is not None:
                            log.info("Datos restablecidos tras %.0fs", down_for)
                            self.on_recovered(down_for, price)
                        self.on_price(now, price)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                log.warning("Sin mensajes en %ss, reconectando", self.stale_seconds)
            except Exception as exc:
                log.warning("Conexión con Binance perdida: %s: %s", type(exc).__name__, exc)

            delay = min(backoff, BACKOFF_MAX) * random.uniform(0.8, 1.2)
            log.info("Reintentando en %.1fs", delay)
            await asyncio.sleep(delay)
            backoff = min(backoff * 2, BACKOFF_MAX)

    @staticmethod
    def _parse(raw: str | bytes) -> float | None:
        try:
            data = json.loads(raw)
            return float(data["c"])
        except (ValueError, KeyError, TypeError):
            log.debug("Mensaje ignorado: %r", raw[:200])
            return None
