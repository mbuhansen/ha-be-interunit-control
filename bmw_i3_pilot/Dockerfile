FROM docker.io/library/python:3.13-slim-bookworm
RUN pip install --no-cache-dir "aiohttp>=3.9" "aiomqtt>=2.0"
COPY bmw_i3_pilot /app/bmw_i3_pilot
COPY integration /app/integration
WORKDIR /app
ARG BUILD_VERSION=dev
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 BUILD_VERSION=${BUILD_VERSION}
CMD ["python", "-m", "bmw_i3_pilot.main"]
