FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# tzdata para que TZ funcione en las horas de los mensajes
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Usuario no-root (uid 1000 = usuario por defecto en Ubuntu, para el volumen de logs)
RUN useradd --uid 1000 --create-home app && mkdir -p /app/logs && chown app:app /app/logs
COPY --chown=app:app main.py .
COPY --chown=app:app btc_monitor/ btc_monitor/
USER app

CMD ["python", "main.py"]
