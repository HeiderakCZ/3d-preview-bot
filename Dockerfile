# STLVIEWER runs on the CPU only: no GPU, no OpenGL, no X server.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libgomp1 is what the NumPy / OpenCASCADE wheels link against.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install . \
 && useradd --create-home --uid 10001 bot \
 && mkdir -p /data/cache \
 && chown -R bot:bot /data

USER bot
WORKDIR /home/bot

VOLUME ["/data"]

ENTRYPOINT ["python", "-m", "stlviewer"]
