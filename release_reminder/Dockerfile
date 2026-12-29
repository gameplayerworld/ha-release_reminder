FROM python:3.13-alpine
RUN apk add --no-cache tzdata && pip install --no-cache-dir aiohttp
COPY app.py /app.py
LABEL io.hass.version="1.1.0" io.hass.type="app" io.hass.arch="aarch64|amd64"
CMD ["python", "-u", "/app.py"]
