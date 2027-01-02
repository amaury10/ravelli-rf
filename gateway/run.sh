#!/usr/bin/with-contenv bashio
# Lance le pont avec le port serie choisi et les identifiants MQTT fournis par Home Assistant.
export RAVELLI_MQTT_PASSWORD="$(bashio::services mqtt "password")"
exec python3 -u /app/bridge.py --backend usb \
    --serial "$(bashio::config "serial_port")" \
    --host "$(bashio::services mqtt "host")" \
    --port "$(bashio::services mqtt "port")" \
    --user "$(bashio::services mqtt "username")" \
    --base "$(bashio::config "base_topic")" \
    --interval "$(bashio::config "interval")"
