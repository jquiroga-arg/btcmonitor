"""Envío de mensajes vía Telegram Bot API (sendMessage) con cola y reintentos."""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
MIN_INTERVAL = 1.0  # segundos entre mensajes (límite de Telegram ~20 msg/min por grupo)
MAX_ATTEMPTS = 4


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, *, dry_run: bool = False, prefix: str = ""):
        self.token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.prefix = prefix
        self._client: httpx.AsyncClient | None = None
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._worker: asyncio.Task | None = None

    async def start(self) -> None:
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(15.0))
        self._worker = asyncio.create_task(self._run_worker(), name="telegram-worker")

    def enqueue(self, text: str) -> None:
        """Encola un mensaje sin bloquear al llamador."""
        self._queue.put_nowait(text)

    async def close(self, timeout: float = 15.0) -> None:
        """Intenta vaciar la cola (hasta `timeout`) y cierra el cliente HTTP."""
        if self._worker:
            try:
                await asyncio.wait_for(self._queue.join(), timeout)
            except asyncio.TimeoutError:
                log.warning("Quedaron %d mensajes sin enviar al cerrar", self._queue.qsize())
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
        if self._client:
            await self._client.aclose()

    async def _run_worker(self) -> None:
        while True:
            text = await self._queue.get()
            try:
                await self.send(text)
            except Exception:  # nunca matar al worker
                log.exception("Error inesperado enviando a Telegram")
            finally:
                self._queue.task_done()
            await asyncio.sleep(MIN_INTERVAL)

    async def send(self, text: str) -> tuple[bool, str]:
        """Envía un mensaje con reintentos. Devuelve (ok, detalle)."""
        text = f"{self.prefix}{text}"
        if self.dry_run:
            log.info("[dry-run] Mensaje a Telegram:\n%s", text)
            return True, "dry-run"

        assert self._client is not None, "llamar a start() antes de send()"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        url = API_URL.format(token=self.token)
        delay = 2.0
        detail = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                resp = await self._client.post(url, json=payload)
                try:
                    body = resp.json()
                except ValueError:
                    body = {}
                if resp.status_code == 200 and body.get("ok"):
                    log.debug("Mensaje enviado a Telegram")
                    return True, "ok"

                detail = f"HTTP {resp.status_code}: {body.get('description', resp.text[:200])}"
                if resp.status_code == 429:
                    wait = float(body.get("parameters", {}).get("retry_after", delay))
                    log.warning("Telegram rate limit, reintento en %.0fs", wait)
                    await asyncio.sleep(wait)
                    continue
                if 400 <= resp.status_code < 500:
                    # Token o chat_id incorrecto, bot fuera del grupo, HTML inválido...
                    log.error("Telegram rechazó el mensaje: %s", detail)
                    return False, detail
            except httpx.HTTPError as exc:
                # No incluir la URL (lleva el token) en el log
                detail = f"{type(exc).__name__}: error de red"
            log.warning("Fallo enviando a Telegram (intento %d/%d): %s", attempt, MAX_ATTEMPTS, detail)
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        log.error("No se pudo enviar el mensaje a Telegram: %s", detail)
        return False, detail
