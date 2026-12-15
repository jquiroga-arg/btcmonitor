# Monitor de BTC → Telegram

Monitorea el precio de BTCUSDT en tiempo real (WebSocket público de Binance, sin API key) y manda alertas a un grupo de Telegram:

- 🔻 **Umbral**: BTC cruza hacia abajo 43.000 USD. No se repite hasta que vuelva a superar 43.500 (histéresis).
- 📉📈 **Movimientos bruscos**: ±1,5% en 5 min y ±3% en 1 h (ventana deslizante), con dirección, % y precios inicial/final.
- ⏱ **Cooldown** de 15 min por tipo de alerta.
- ⚠️✅ **Conexión**: reconexión automática con backoff; aviso si no llegan precios por más de 2 min y otro cuando vuelve.

Todo es configurable en `.env` (ver `.env.example`).

## 1. Preparar Telegram

1. Crear un bot con [@BotFather](https://t.me/BotFather) y copiar el token.
2. Agregar el bot al grupo y mandar un mensaje cualquiera en el grupo.
3. Obtener el chat ID abriendo `https://api.telegram.org/bot<TOKEN>/getUpdates` (campo `chat.id`, en grupos empieza con `-100…`).

## 2. Generar la imagen (en Windows)

```powershell
.\build-image.ps1                      # versión = fecha-hora
.\build-image.ps1 -Version 1.0.0       # versión explícita
.\build-image.ps1 -Platform linux/arm64  # si el servidor es ARM
```

Si PowerShell bloquea el script: `powershell -ExecutionPolicy Bypass -File .\build-image.ps1`.

Deja en `dist\` la imagen (`btc-monitor_<version>.tar.gz`, con los tags `<version>` y `latest`), su checksum, `docker-compose.yml` y `.env.example`. Al final imprime los comandos para copiar e instalar.

## 3a. Correr en el servidor Linux (Docker Compose)

Copiar los archivos de `dist\` al servidor (p.ej. con `scp`) y ahí:

```bash
cd ~/btc-monitor
sha256sum -c btc-monitor_<version>.sha256
docker load -i btc-monitor_<version>.tar.gz
cp -n .env.example .env           # la primera vez: completar TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID
mkdir -p logs                     # para que el volumen de logs quede con tu usuario
docker compose up -d              # arranca en segundo plano (se reinicia solo)
docker compose logs -f            # ver logs

docker compose run --rm btc-monitor python main.py --test        # mensaje de prueba
docker compose run --rm btc-monitor python main.py --simulate    # simulación
```

El `docker-compose.yml` usa `btc-monitor:latest` y declara todas las variables con sus valores por defecto. En el `.env` solo hacen falta el token y el chat ID; cualquier otra variable que pongas ahí (umbral, cooldown, `TZ`…) pisa el valor por defecto.

**Actualizar a una versión nueva:** generar otra imagen, copiarla, `docker load -i …` y `docker compose up -d` (recrea el contenedor con el nuevo `latest`; el `.env` se conserva).

Los logs quedan también en `./logs/btc_monitor.log`. Para horas locales en los mensajes, ajustá `TZ` en `.env` (p.ej. `TZ=America/Argentina/Buenos_Aires`).

## 3b. Correr local (sin Docker)

Requiere Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # completar TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID

python main.py --test             # manda un mensaje de prueba al grupo
python main.py --simulate         # dispara cada tipo de alerta con precios falsos
python main.py --simulate --dry-run   # igual, sin enviar nada a Telegram
python main.py                    # monitor en tiempo real
```

## Simulación

`--simulate` recorre un escenario de precios falsos (~10 h simuladas en unos segundos) usando la misma lógica que el monitor real y tu configuración del `.env`: caída y subida para cada ventana, cruce del umbral, rebote sin rearme (no repite), rearme, nuevo cruce dentro del cooldown (suprimido) y una caída de conexión de 3 min. Los mensajes llegan al grupo con el prefijo 🧪 [SIMULACIÓN] y al final se imprime un resumen ✔/✘.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Notas

- Si `stream.binance.com` no responde desde tu red, usar `BINANCE_WS_BASE=wss://data-stream.binance.vision/ws`.
- Al arrancar con el precio ya debajo del umbral no se manda alerta; se arma cuando supera el precio de rearme (43.500).
