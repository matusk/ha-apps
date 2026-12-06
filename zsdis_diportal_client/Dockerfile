ARG BUILD_FROM=ghcr.io/home-assistant/base-python:3.13-alpine3.23
FROM $BUILD_FROM

# Install timezone database for Europe/Bratislava zoneinfo support on Alpine
RUN apk add --no-cache tzdata

# Install Python dependencies
COPY requirements.txt /tmp/
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt \
    && rm -f /tmp/requirements.txt

# Copy add-on files
COPY run.sh /
COPY *.py /app/

RUN chmod a+x /run.sh

WORKDIR /app

LABEL \
    org.opencontainers.image.title="ZSDIS Diportal Client" \
    org.opencontainers.image.description="Fetches daily energy consumption from ZSDIS diportal.sk and integrates with the Home Assistant Energy Dashboard" \
    org.opencontainers.image.source="https://github.com/matusk/ha-apps" \
    org.opencontainers.image.licenses="MIT"

CMD ["/run.sh"]
