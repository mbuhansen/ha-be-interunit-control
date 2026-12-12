FROM docker.io/library/python:3.13-slim-bookworm
RUN pip install --no-cache-dir "aiohttp>=3.9" "aiomqtt>=2.0"
COPY be_interunit_control /app/be_interunit_control
COPY integration /app/integration
WORKDIR /app
ARG BUILD_VERSION=dev
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 BUILD_VERSION=${BUILD_VERSION}
CMD ["python", "-m", "be_interunit_control.main"]
