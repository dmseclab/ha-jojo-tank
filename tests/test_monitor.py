"""Regression coverage for measurements, persistence and MQTT callbacks."""

import unittest

from tests.support import Clock, Harness, calculations, sensor, binary_sensor, config_flow, integration


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        Clock.reset()
        self.h = await Harness().setup()

    async def test_rising_and_falling_levels_are_immediate(self):
        for volume in (4500, 5000, 4600, 0, 5250):
            self.h.send(volume)
            self.assertAlmostEqual(calculations.volume(self.h.runtime['latest'], self.h.entry), volume)
            self.assertTrue(self.h.runtime['online'])

    async def test_retained_payload_does_not_overwrite_live_measurement(self):
        self.h.send(4500)
        last = self.h.runtime['last_reading']
        self.h.send(5000, retain=True)
        self.assertAlmostEqual(calculations.volume(self.h.runtime['latest'], self.h.entry), 4500)
        self.assertEqual(self.h.runtime['last_reading'], last)

    async def test_invalid_payload_does_not_replace_measurement_or_timestamp(self):
        self.h.send(4500)
        latest = self.h.runtime['latest']
        last = self.h.runtime['last_reading']
        for value in [None, True, 'NaN', 'Infinity', [], {}]:
            self.h.send(payload={'voltage_mv': value})
        self.assertIs(self.h.runtime['latest'], latest)
        self.assertEqual(self.h.runtime['last_reading'], last)

    async def test_last_reading_is_stable_on_dispatcher_updates(self):
        self.h.send(4500)
        description = next(x for x in sensor.SENSORS if x.key == 'last_reading')
        entity = sensor.JoJoTankSensor(self.h.hass, self.h.entry, description)
        first = entity._attr_native_value
        self.h.settle()
        entity._handle_update()
        self.assertEqual(entity._attr_native_value, first)
        self.assertFalse(entity._attr_should_poll)

    async def test_unload_flushes_measurement_and_unsubscribes(self):
        self.h.send(4500)
        last = self.h.runtime['last_reading']
        await integration.async_unload_entry(self.h.hass, self.h.entry)
        self.assertTrue(self.h.hass.unsubscribed)
        self.assertIsNone(self.h.hass.store.pending)
        self.assertEqual(set(self.h.hass.store.saved), {'latest', 'last_reading'})
        h = await Harness(saved=self.h.hass.store.saved).setup()
        self.assertEqual(h.runtime['last_reading'], last)
        self.assertAlmostEqual(calculations.volume(h.runtime['latest'], h.entry), 4500)

    async def test_legacy_storage_preserves_measurement_and_removes_history(self):
        saved = {'latest': {'voltage_mv': 1200}, 'last_reading': Clock.now.isoformat(),
                 'last_refill_amount': 500, 'last_refill_time': 'bad', 'refill_history': [{}]}
        h = await Harness(saved=saved).setup()
        self.assertEqual(set(h.hass.store.saved), {'latest', 'last_reading'})
        self.assertAlmostEqual(calculations.volume(h.runtime['latest'], h.entry), 4200)
        self.assertEqual(h.runtime['last_reading'], Clock.now)
        self.assertFalse(h.runtime['online'])

    async def test_malformed_saved_state_is_tolerated(self):
        h = await Harness(saved={'latest': [], 'last_reading': 'bad'}).setup()
        self.assertEqual(h.runtime['latest'], {})
        self.assertIsNone(h.runtime['last_reading'])

    async def test_shared_current_fallback_and_low_water_hysteresis(self):
        low = binary_sensor.JoJoLowWaterBinarySensor(self.h.hass, self.h.entry)
        for percent, expected in [(19, True), (21, True), (22, False), (20, True)]:
            self.h.send(payload={'current_raw_ma':4+percent/100*7.5})
            low._handle_update()
            self.assertEqual(low._attr_is_on, expected)
        self.assertFalse(low._attr_should_poll)
        self.assertAlmostEqual(calculations.volume({'current_raw_ma':11.5}, self.h.entry),5250)

    async def test_bad_calibration_never_divides_or_publishes_nan(self):
        for options in [{'sense_resistor':0}, {'full_current':4}, {'tank_capacity':float('inf')}]:
            h = await Harness(**options).setup()
            self.assertIsNone(calculations.volume({'voltage_mv':1380}, h.entry))
        values = dict(self.h.entry.data, sense_resistor=float('nan'))
        self.assertEqual(config_flow._validate(values), {'sense_resistor':'invalid_number'})

    async def test_expiry_keeps_last_known_value_and_marks_offline(self):
        self.h.send(4500)
        description = next(x for x in sensor.SENSORS if x.key == 'volume')
        entity = sensor.JoJoTankSensor(self.h.hass, self.h.entry, description)
        online = binary_sensor.JoJoArduinoOnlineBinarySensor(self.h.hass, self.h.entry)
        self.assertTrue(online._attr_is_on)
        last = self.h.runtime['last_reading']
        self.h.settle(16)
        entity._handle_update()
        online._handle_update()
        self.assertEqual(entity._attr_native_value, 4500)
        self.assertTrue(entity._attr_extra_state_attributes['stale'])
        self.assertFalse(online._attr_is_on)
        self.assertEqual(last, self.h.runtime['last_reading'])
        self.h.send(4400)
        online._handle_update()
        self.assertTrue(online._attr_is_on)

    async def test_restart_restores_snapshot_without_claiming_online(self):
        self.h.send(4500)
        last = self.h.runtime['last_reading']
        await integration.async_unload_entry(self.h.hass, self.h.entry)
        h = await Harness(saved=self.h.hass.store.saved).setup()
        h.send(5250, retain=True)
        self.assertFalse(h.runtime['online'])
        self.assertEqual(h.runtime['last_reading'], last)
        self.assertAlmostEqual(calculations.volume(h.runtime['latest'],h.entry),4500)

    async def test_first_retained_payload_is_known_value_with_unknown_age(self):
        self.h.send(5000, retain=True)
        self.assertFalse(self.h.runtime['online'])
        self.assertIsNone(self.h.runtime['last_reading'])
        self.assertAlmostEqual(calculations.volume(self.h.runtime['latest'],self.h.entry),5000)

    async def test_telemetry_timeout_option_is_used(self):
        h = await Harness(telemetry_timeout=30).setup()
        h.send(4500)
        h.settle(20)
        self.assertTrue(h.runtime['online'])
        h.settle(11)
        self.assertFalse(h.runtime['online'])

    async def test_snapshot_omits_nonfinite_diagnostics_and_unknown_fields(self):
        import json
        self.h.send(payload={'voltage_mv':1200,'wifi_rssi':float('nan'),'unused':float('inf'),'firmware':'6.1.0'})
        saved = self.h.pending_data()
        json.dumps(saved, allow_nan=False)
        self.assertNotIn('wifi_rssi',saved['latest'])
        self.assertNotIn('unused',saved['latest'])


if __name__ == '__main__':
    unittest.main()
