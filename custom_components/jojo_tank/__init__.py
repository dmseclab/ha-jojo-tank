"""JoJo Tank Monitor integration."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .compensation import apply_compensation
from .calculations import finite_float, payload_float, setting as _setting, volume as _volume_from_payload
from .const import (
    CONF_MQTT_TOPIC, CONF_TELEMETRY_TIMEOUT, DEFAULT_TELEMETRY_TIMEOUT,
    DATA_ONLINE, DATA_TELEMETRY_TIMER, DATA_LATEST, DATA_UNSUB,
    DOMAIN, PLATFORMS, SIGNAL_UPDATE,
)

_LOGGER = logging.getLogger(__name__)
STORAGE_VERSION = 1
TELEMETRY_NUMERIC_KEYS = (
    "raw_adc", "voltage_mv", "current_raw_ma", "wifi_rssi", "uptime_seconds",
)


def _telemetry_snapshot(payload: dict) -> dict:
    """Persist only finite diagnostics used by this integration."""
    snapshot = {}
    for key in TELEMETRY_NUMERIC_KEYS:
        if (value := payload_float(payload, key)) is not None:
            snapshot[key] = value
    if isinstance(payload.get("firmware"), str):
        snapshot["firmware"] = payload["firmware"]
    return snapshot


def _saved_datetime(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if value else None
        if parsed is not None and parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Remove obsolete v1 settings and entities without recreating the tank."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        from homeassistant.helpers import entity_registry as er

        obsolete_settings = {"refill_threshold", "refill_timeout", "reset_refill_history"}
        registry = er.async_get(hass)
        for key in (
            "refill_status", "refill_threshold", "last_refill_amount",
            "last_refill_time", "last_refill", "refill_history",
        ):
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_{key}"
            )
            if entity_id is not None:
                entity = registry.async_get(entity_id)
                if entity is not None and entity.config_entry_id == entry.entry_id:
                    registry.async_remove(entity_id)
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k not in obsolete_settings},
            options={k: v for k, v in entry.options.items() if k not in obsolete_settings},
            version=2,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await mqtt.async_wait_for_mqtt_client(hass):
        return False

    hass.data.setdefault(DOMAIN, {})
    store = Store[dict](hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
    saved = await store.async_load() or {}
    if not isinstance(saved, dict):
        saved = {}
    runtime = {
        DATA_LATEST: saved.get(DATA_LATEST, {}) if isinstance(saved.get(DATA_LATEST), dict) else {},
        "last_reading": _saved_datetime(saved.get("last_reading")),
        "last_live_message": None,
        DATA_ONLINE: False,
        DATA_TELEMETRY_TIMER: None,
        "store": store,
    }
    if _volume_from_payload(runtime[DATA_LATEST], entry) is None:
        runtime[DATA_LATEST] = {}
        runtime["last_reading"] = None
    else:
        original = runtime[DATA_LATEST]
        runtime[DATA_LATEST] = _telemetry_snapshot(original)
        # Preserve last known corrected depth while offline after reload.
        if _setting(entry, "temperature_compensation", False):
            correction = finite_float(original.get("_temperature_correction_mm"))
            if correction is not None and 0 <= correction <= 100:
                runtime[DATA_LATEST]["_temperature_correction_mm"] = correction
                runtime[DATA_LATEST]["_compensation_status"] = "Saved measurement; waiting for live telemetry"
                temperature = finite_float(original.get("_ambient_temperature_c"))
                if temperature is not None:
                    runtime[DATA_LATEST]["_ambient_temperature_c"] = temperature
    hass.data[DOMAIN][entry.entry_id] = runtime
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    def measurement_data() -> dict:
        return {
            DATA_LATEST: runtime[DATA_LATEST],
            "last_reading": runtime["last_reading"].isoformat() if runtime["last_reading"] else None,
        }

    # Rewrite legacy storage in place, retaining the last valid measurement.
    if set(saved) - {DATA_LATEST, "last_reading"}:
        await store.async_save(measurement_data())

    @callback
    def save_measurement() -> None:
        store.async_delay_save(measurement_data, 1.0)

    @callback
    def expire_telemetry(_now=None) -> None:
        runtime[DATA_ONLINE] = False
        runtime[DATA_TELEMETRY_TIMER] = None
        async_dispatcher_send(hass, f"{SIGNAL_UPDATE}_{entry.entry_id}")

    @callback
    def message_received(msg: mqtt.ReceiveMessage) -> None:
        try:
            payload = json.loads(msg.payload)
        except (json.JSONDecodeError, TypeError):
            _LOGGER.warning("Invalid JSON received on %s", msg.topic)
            return
        if not isinstance(payload, dict):
            _LOGGER.warning("Expected JSON object on %s", msg.topic)
            return
        if _volume_from_payload(payload, entry) is None:
            _LOGGER.warning("Invalid tank measurement received on %s", msg.topic)
            return
        payload = _telemetry_snapshot(payload)
        now = datetime.now(timezone.utc)
        retained = getattr(msg, "retain", False)
        # A broker snapshot may seed an empty display; it cannot replace a live
        # measurement or establish freshness. Its measurement age is unknown.
        if retained:
            if not runtime[DATA_LATEST]:
                runtime[DATA_LATEST] = payload
                async_dispatcher_send(hass, f"{SIGNAL_UPDATE}_{entry.entry_id}")
            return
        apply_compensation(payload, entry, hass, now)
        runtime["last_reading"] = now
        runtime[DATA_LATEST] = payload
        runtime["last_live_message"] = now
        runtime[DATA_ONLINE] = True
        if cancel := runtime.get(DATA_TELEMETRY_TIMER):
            cancel()
        timeout = float(_setting(entry, CONF_TELEMETRY_TIMEOUT, DEFAULT_TELEMETRY_TIMEOUT))
        runtime[DATA_TELEMETRY_TIMER] = async_call_later(
            hass, timedelta(minutes=timeout), expire_telemetry
        )
        save_measurement()
        async_dispatcher_send(hass, f"{SIGNAL_UPDATE}_{entry.entry_id}")

    runtime[DATA_UNSUB] = await mqtt.async_subscribe(hass, entry.data[CONF_MQTT_TOPIC], message_received, qos=0)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        # Do not leave a subscribed callback/timer running after failed setup.
        runtime[DATA_UNSUB]()
        if cancel := runtime.get(DATA_TELEMETRY_TIMER):
            cancel()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime = hass.data[DOMAIN].pop(entry.entry_id)
        if unsub := runtime.get(DATA_UNSUB):
            unsub()
        if cancel := runtime.get(DATA_TELEMETRY_TIMER):
            cancel()
        # Flush any delayed save before discarding the runtime.
        await runtime["store"].async_save({
            DATA_LATEST: runtime[DATA_LATEST],
            "last_reading": runtime["last_reading"].isoformat() if runtime["last_reading"] else None,
        })
    return unloaded
