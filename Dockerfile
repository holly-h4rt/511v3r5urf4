FROM denoland/deno:bin-2.9.9 AS deno

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DOWNLOAD_DIR=/data \
    DENO_DIR=/data/deno

# Pull Debian security updates. libmbedcrypto16 and libxml2 (both pulled in by
# ffmpeg) have no fixed version in Debian 13 yet; rebuild regularly to pick up
# fixes as they land.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=deno /deno /usr/local/bin/deno
RUN deno --version

WORKDIR /app

COPY requirements.txt ./
# pip is only needed at build time. Dropping it also removes the msgpack,
# urllib3 and setuptools copies it vendors, which scanners flag as vulnerable.
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
    && rm -rf /usr/local/lib/python3*/site-packages/pip \
              /usr/local/lib/python3*/site-packages/pip-*.dist-info \
    && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.*

COPY app ./app

RUN useradd --create-home --uid 10001 --user-group bot \
    && mkdir -p /data/deno \
    && chown -R bot:bot /data /app

USER bot

# Long polling exposes no local endpoint, so check that the bot is still PID 1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import sys; sys.exit(0 if b'app' in open('/proc/1/cmdline', 'rb').read() else 1)"

CMD ["python", "-m", "app"]
