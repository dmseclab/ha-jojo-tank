# JoJo Water Tank Monitor for Home Assistant

**JoJo Tank Monitor** is an open-source Home Assistant custom integration for monitoring JoJo Tanks and other water-storage tanks from MQTT telemetry produced by an Arduino-compatible controller and a 4–20 mA level/pressure sensor.

The integration converts raw telemetry into tank percentage, water depth, available litres, low-water state and diagnostics. Tank calibration and behaviour are configured in Home Assistant; the Arduino remains the telemetry source.

## Integration version

**JoJo Tank Monitor integration: v2.0.0**  
**Validated reference Arduino firmware: 6.1.0**

The preceding v1.0.0 release completed clean-install acceptance on 2026-10-17. Version 2.0.0 simplifies the integration to tank monitoring. Arduino firmware is versioned and validated separately; firmware changes do not share the integration release lifecycle.

## Features

- Home Assistant custom integration with Config Flow and local branding
- HACS-compatible repository structure
- MQTT-based local communication; no cloud service required
- Tank percentage, water depth and calculated litres
- Configurable capacity, height and empty/full current calibration
- Raw ADC, voltage, current, Wi-Fi, uptime and firmware diagnostics
- Configurable low-water threshold with hysteresis
- Independent estimation reserve level
- Last-known-value handling and Arduino Online status during telemetry loss
- Persistent last-known measurements across Home Assistant restarts
- Optional ambient-temperature correction, disabled by default
- Home Assistant Recorder support without requiring InfluxDB or Grafana
- MIT licensed

## Installation with HACS

Until the project is included in HACS defaults:

1. Open HACS in Home Assistant.
2. Add `https://github.com/dmseclab/ha-jojo-tank` as a custom repository of type **Integration**.
3. Download **JoJo Tank Monitor** and restart Home Assistant if requested.
4. Go to **Settings → Devices & services → Add Integration**.
5. Search for **JoJo Tank Monitor** and complete the configuration flow.

See [Installation and calibration](docs/INSTALLATION.md) for the complete setup procedure and [Troubleshooting](docs/TROUBLESHOOTING.md) for operational diagnostics.

## Reference installation

The validated reference installation uses:

| Setting | Reference value |
| --- | ---: |
| Tank | JoJo vertical 5,250 L |
| Usable full water depth | 1,900 mm |
| Controller | Arduino UNO R4 WiFi |
| Sensor/interface | 4–20 mA submersible sensor / DFRobot SEN0262 |
| Arduino analog input | A2 |
| Empty calibration | 4.00 mA |
| Full calibration | 11.50 mA |
| Sense resistor | 120 ohm |
| Publish interval | 5 minutes |
| Arduino offline timeout | 15 minutes |
| Estimation reserve | 10% |

These values describe the reference installation; other tanks/sensors must be calibrated to their own hardware.

## Telemetry freshness

Telemetry expiry does not erase the last valid tank reading. Instead, `Arduino Online` becomes disconnected and the retained measurements are marked stale. A later valid live payload restores normal online state. Retained MQTT startup data does not falsely prove live connectivity.

## Upgrading from v1.0.0

Back up Home Assistant before upgrading. Version 2 removes refill detection, its six sensors and related settings because changes in water level alone cannot reliably distinguish refills from measurement variation. Check dashboards, templates and automations for references to the removed sensors. The upgrade retains the existing tank configuration, remaining entity IDs and last valid measurement; it removes integration-specific refill history. No Recorder purge is performed. To roll back, restore the pre-upgrade backup rather than simply downgrading the integration.

## Low water and temperature correction

Low Water is configurable and uses hysteresis. Alarm automations should consider `Arduino Online` when deciding whether a level is current.

Ambient-temperature correction is optional and **disabled by default**. Enable it only when simultaneous physical/electronic measurements demonstrate a repeatable temperature-related error. Raw ADC, voltage and current are never altered by temperature correction.

## Documentation

- [Documentation index](docs/README.md)
- [Installation and calibration](docs/INSTALLATION.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Clean-install validation](docs/CLEAN_INSTALL_VALIDATION.md)
- [v1.0.0 release gate](docs/V1_RELEASE_GATE.md)
- [Arduino firmware](firmware/README.md)
- [Changelog](CHANGELOG.md)

The Arduino firmware is deliberately treated as a related but separate component. Integration v2.0.0 retains firmware 6.1.0 as the validated production firmware; later firmware revisions must complete their own physical validation before promotion.

## Development checks

From the repository root:

```bash
python -m unittest discover -s tests -v
python -m compileall -q custom_components tests tools ha_tests
```

Home Assistant runtime tests use the pinned compatibility baseline in `requirements-test-ha.txt`. GitHub Actions runs the regression suite and firmware compilation checks. The optional `tools/mqtt_simulator.py` publishes only to a `jojo_test/` namespace and is used for isolated clean-install acceptance testing.

## Security and repository governance

Never commit Wi-Fi passwords, MQTT passwords, Home Assistant tokens, API keys or other credentials. The public repository is readable and forkable; changes to the original project are maintained through the protected default branch and controlled pull-request workflow.

## License

This project is licensed under the MIT License. See `LICENSE`.

Copyright (c) 2026 dmseclab
