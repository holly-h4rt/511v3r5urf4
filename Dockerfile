FROM denoland/deno:bin-2.9.9 AS deno

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DOWNLOAD_DIR=/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=deno /deno /usr/local/bin/deno
RUN deno --version

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd --create-home --uid 10001 --user-group bot \
    && mkdir -p /data \
    && chown -R bot:bot /data /app

USER bot

# Long polling exposes no local endpoint, so check that the bot is still PID 1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import sys; sys.exit(0 if b'app' in open('/proc/1/cmdline', 'rb').read() else 1)"

CMD ["python", "-m", "app"]
