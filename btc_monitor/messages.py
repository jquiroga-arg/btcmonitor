"""Formateo de mensajes para Telegram (parse_mode=HTML)."""

from __future__ import annotations

from datetime import datetime
from html import escape

from .alerts import Alert
from .config import Config


def fmt_price(value: float, decimals: int = 2) -> str:
    """45123.4 -> '45.123,40' (formato español)."""
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def fmt_pct(value: float) -> str:
    return f"{value:+.2f}%".replace(".", ",")


def fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S")


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def format_alert(alert: Alert, cfg: Config) -> str:
    asset = escape(cfg.asset)
    d = alert.data
    if alert.kind == "threshold":
        return (
            f"🔻 <b>{asset} por debajo de {fmt_price(d['threshold'], 0)} USD</b>\n\n"
            f"💵 Precio: <b>{fmt_price(alert.price)} USD</b>\n"
            f"🔁 La alerta se rearma al superar {fmt_price(d['rearm'], 0)} USD\n"
            f"🕒 {fmt_time(alert.ts)}"
        )

    if alert.kind == "move":
        up = d["direction"] == "up"
        icon, verb = ("📈", "Subida") if up else ("📉", "Caída")
        return (
            f"{icon} <b>{verb} brusca de {asset}</b> (ventana {d['window_label']})\n\n"
            f"📊 Cambio: <b>{fmt_pct(d['change_pct'])}</b> en {fmt_duration(alert.ts - d['start_ts'])}\n"
            f"▫️ Precio inicial: {fmt_price(d['start_price'])} USD\n"
            f"▪️ Precio final: <b>{fmt_price(d['end_price'])} USD</b>\n"
            f"🕒 {fmt_time(alert.ts)}"
        )

    return escape(f"Alerta {alert.key}: {alert.price}")


def format_outage(last_data_ts: float, now: float) -> str:
    return (
        "⚠️ <b>Sin datos de Binance</b>\n\n"
        f"No llegan precios desde las {datetime.fromtimestamp(last_data_ts).strftime('%H:%M:%S')} "
        f"({fmt_duration(now - last_data_ts)}). Reintentando la conexión…"
    )


def format_recovered(duration: float, price: float, cfg: Config) -> str:
    return (
        "✅ <b>Conexión con Binance restablecida</b>\n\n"
        f"⏱ Estuvo caída {fmt_duration(duration)}\n"
        f"💵 {escape(cfg.asset)}: <b>{fmt_price(price)} USD</b>"
    )


def format_config_summary(cfg: Config) -> str:
    rules = ", ".join(
        f"±{fmt_price(r.pct, 1)}% en {r.label}" for r in cfg.move_rules
    ) or "ninguna"
    return (
        f"• Umbral: {fmt_price(cfg.price_threshold, 0)} USD "
        f"(rearme {fmt_price(cfg.price_rearm, 0)})\n"
        f"• Movimientos: {rules}\n"
        f"• Cooldown: {fmt_duration(cfg.cooldown_seconds)} por tipo"
    )


def format_startup(cfg: Config) -> str:
    return (
        f"🟢 <b>Monitor de {escape(cfg.asset)} iniciado</b>\n\n"
        f"{format_config_summary(cfg)}"
    )


def format_shutdown(cfg: Config) -> str:
    return f"🔴 <b>Monitor de {escape(cfg.asset)} detenido</b>"


def format_test(cfg: Config) -> str:
    return (
        "🤖 <b>Mensaje de prueba</b>\n\n"
        f"El bot de alertas de {escape(cfg.asset)} puede escribir en este grupo ✅\n\n"
        f"{format_config_summary(cfg)}\n"
        f"🕒 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )
