FROM python:3.13-alpine
RUN apk add --no-cache tzdata && pip install --no-cache-dir aiohttp pillow
COPY app.py notify.py search.py /
LABEL io.hass.version="1.5.1" io.hass.type="app" io.hass.arch="aarch64|amd64"
CMD ["python", "-u", "/app.py"]
