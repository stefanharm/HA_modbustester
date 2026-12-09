FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip3 install --no-cache-dir -r /app/requirements.txt

COPY app /app
COPY config.yaml /app/addon_config.yaml

LABEL \
  io.hass.type="app" \
  io.hass.name="Modbus RTU Tester"

CMD ["python3", "/app/main.py"]
