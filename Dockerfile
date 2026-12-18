# Works on Raspberry Pi (arm64 and 32-bit armv7) and on regular PCs (amd64).
# Only the Python standard library is used: small image, nothing to compile on the Pi.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    HEALTH_PORT=8080

RUN useradd --uid 1000 --create-home agent \
    && mkdir -p /data && chown agent:agent /data

WORKDIR /app
COPY agent ./agent

USER agent
VOLUME ["/data"]
EXPOSE 8080

# Marks the container as unhealthy in `docker ps` if a loop hangs.
# (The agent's own watchdog then exits so the restart policy brings it back.)
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"HEALTH_PORT\",\"8080\")}/health', timeout=3)" || exit 1

CMD ["python", "-m", "agent"]
