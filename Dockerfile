FROM python:3.11-slim

LABEL org.opencontainers.image.title="HA-PVOpt Agent"
LABEL org.opencontainers.image.description="OpenClaw PV Optimisation Agent for Home Assistant"
LABEL org.opencontainers.image.source="https://github.com/ZaviiNet/HA-PVOpt-Agent"

WORKDIR /app

# Install dependencies first (layer-cached)
COPY pyproject.toml ./
RUN pip install --no-cache-dir .

# Copy agent source
COPY agent/ ./agent/

# Config is mounted at runtime
VOLUME ["/app/config"]

ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["pvopt-agent", "--config", "/app/config/config.yaml"]
