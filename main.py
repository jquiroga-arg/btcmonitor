"""Monitor de precio de BTC (Binance WebSocket) con alertas a Telegram.

    python main.py                       monitor en tiempo real
    python main.py --test                manda un mensaje de prueba al grupo
    python main.py --simulate            precios falsos que disparan cada alerta
    python main.py --simulate --dry-run  igual, pero sin enviar nada a Telegram
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from btc_monitor.alerts import AlertEngine
from btc_monitor.config import Config, ConfigError, load_config
from btc_monitor.feed import BinanceFeed
from btc_monitor.logging_setup import setup_logging
from btc_monitor.messages import (
    format_alert,
    format_outage,
    format_recovered,
    format_shutdown,
    format_startup,
    format_test,
)
from btc_monitor.simulate import run_simulation
from btc_monitor.telegram import TelegramNotifier

log = logging.getLogger("btc_monitor")

PRICE_LOG_EVERY = 60  # segundos entre logs INFO del precio


async def run_test(cfg: Config) -> int:
    notifier = TelegramNotifier(cfg.telegram_token, cfg.telegram_chat_id)
    await notifier.start()
    try:
        ok, detail = await notifier.send(format_test(cfg))
    finally:
        await notifier.close()
    if ok:
        log.info("Mensaje de prueba enviado correctamente ✅")
        return 0
    log.error("No se pudo enviar el mensaje de prueba: %s", detail)
    return 1


async def run_monitor(cfg: Config) -> int:
    notifier = TelegramNotifier(cfg.telegram_token, cfg.telegram_chat_id)
    await notifier.start()
    engine = AlertEngine(cfg)
    last_price_log = 0.0

    def on_price(ts: float, price: float) -> None:
        nonlocal last_price_log
        if ts - last_price_log >= PRICE_LOG_EVERY:
            log.info("%s = %.2f", cfg.symbol, price)
            last_price_log = ts
        else:
            log.debug("%s = %.2f", cfg.symbol, price)
        for alert in engine.process(ts, price):
            notifier.enqueue(format_alert(alert, cfg))

    feed = BinanceFeed(
        cfg.ws_url,
        on_price=on_price,
        on_outage=lambda last, now: notifier.enqueue(format_outage(last, now)),
        on_recovered=lambda dur, price: notifier.enqueue(format_recovered(dur, price, cfg)),
        outage_seconds=cfg.outage_alert_seconds,
        stale_seconds=cfg.stale_timeout_seconds,
    )

    # SIGTERM/SIGINT (docker compose stop, Ctrl+C) -> cierre ordenado.
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: Ctrl+C llega como KeyboardInterrupt/CancelledError

    log.info("Iniciando monitor de %s (%s)", cfg.symbol, cfg.ws_url)
    notifier.enqueue(format_startup(cfg))
    feed_task = asyncio.create_task(feed.run(), name="binance-feed")
    stop_task = asyncio.create_task(stop.wait(), name="stop-signal")
    exit_code = 0
    try:
        done, _ = await asyncio.wait({feed_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
        if feed_task in done and feed_task.exception():
            log.error("El feed terminó con error", exc_info=feed_task.exception())
            exit_code = 1
        else:
            log.info("Señal de parada recibida")
    finally:
        for task in (feed_task, stop_task):
            task.cancel()
        await asyncio.gather(feed_task, stop_task, return_exceptions=True)
        notifier.enqueue(format_shutdown(cfg))
        await notifier.close(timeout=10)
        log.info("Monitor detenido")
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor de BTC con alertas a Telegram")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test", action="store_true", help="enviar un mensaje de prueba y salir")
    mode.add_argument("--simulate", action="store_true", help="simular precios para disparar cada alerta")
    parser.add_argument("--dry-run", action="store_true", help="con --simulate: no enviar a Telegram, solo loguear")
    args = parser.parse_args()
    if args.dry_run and not args.simulate:
        parser.error("--dry-run solo se usa junto con --simulate")

    try:
        cfg = load_config()
    except ConfigError as exc:
        setup_logging()
        log.error("Configuración inválida: %s", exc)
        return 2
    setup_logging(cfg.log_level, cfg.log_file)

    if not args.dry_run:
        try:
            cfg.require_telegram()
        except ConfigError as exc:
            log.error("%s", exc)
            return 2

    if args.test:
        coro = run_test(cfg)
    elif args.simulate:
        coro = run_simulation(cfg, dry_run=args.dry_run)
    else:
        coro = run_monitor(cfg)

    try:
        return asyncio.run(coro)
    except KeyboardInterrupt:
        log.info("Interrumpido por el usuario")
        return 130


if __name__ == "__main__":
    sys.exit(main())
