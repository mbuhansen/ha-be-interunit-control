# BMW i3 Battery Pilot outside Home Assistant OS. Build from the repository root:
#   docker build -f docker/Dockerfile -t bmw-i3-pilot .
#   docker run -d -p 8099:8099 -v bmw-i3-pilot:/data \
#     -e MQTT_HOST=192.168.1.10 -e MQTT_USER=... -e MQTT_PASS=... \
#     -e HA_URL=http://homeassistant.local:8123 -e HA_TOKEN=<long-lived token> bmw-i3-pilot
# Without HA_URL/HA_TOKEN it runs without Predbat's forecast (no balancing window) and without notifications.
FROM docker.io/library/python:3.13-slim-bookworm
RUN pip install --no-cache-dir "aiohttp>=3.9" "aiomqtt>=2.0"
COPY bmw_i3_pilot/bmw_i3_pilot /app/bmw_i3_pilot
WORKDIR /app
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 PORT=8099
VOLUME /data
EXPOSE 8099
CMD ["python", "-m", "bmw_i3_pilot.main"]
