FROM python:3.12-slim-bookworm AS build
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=build /install /usr/local
RUN mkdir -p /data
VOLUME /data

# Healthy while at least one battery has been read recently.
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 \
    CMD ["python", "-m", "bmsvision.healthcheck"]

# Bluetooth is reached through the host's BlueZ over D-Bus (mount /var/run/dbus, see compose file).
ENTRYPOINT ["python", "-m", "bmsvision"]
