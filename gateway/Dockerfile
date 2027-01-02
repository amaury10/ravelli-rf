ARG BUILD_FROM
FROM $BUILD_FROM
RUN apk add --no-cache python3 py3-pip \
    && pip3 install --no-cache-dir --break-system-packages "pyserial>=3.5" "paho-mqtt>=2.0"
COPY bridge.py ravelli_usb.py run.sh /app/
RUN chmod a+x /app/run.sh
CMD ["/app/run.sh"]
