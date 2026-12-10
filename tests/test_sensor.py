"""Tests for the Ista Calista sensor platform."""

import copy
import logging
from types import SimpleNamespace

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import STATE_UNAVAILABLE, UnitOfEnergy
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ista_calista.const import DOMAIN
from custom_components.ista_calista.sensor import SENSOR_DESCRIPTIONS, IstaSensor
from pycalista_ista import HeatingDevice

from .const import (
    MOCK_ACCOUNT,
    MOCK_BILLED_READINGS,
    MOCK_CONFIG,
    MOCK_DEVICE_NO_LOCATION,
    MOCK_DEVICES,
    MOCK_GENERIC_DEVICE,
    MOCK_INVOICES,
)

# Account-level unique IDs carry the property namespace of the entry.
ACCOUNT_NAMESPACE = f"{MOCK_CONFIG['email']}:{MOCK_ACCOUNT.account_id}"


def _description(key):
    return next(d for d in SENSOR_DESCRIPTIONS if d.key == key)


def _sensor_for(device, key):
    coordinator = SimpleNamespace(
        data={"devices": {device.serial_number: device}, "billed_readings": [], "invoices": []}
    )
    return IstaSensor(coordinator, device.serial_number, _description(key))


def test_timestamp_sensor_has_no_unit_even_when_device_has_unit():
    """last_reading_date must not inherit kWh/m3 from its meter (#6)."""
    sensor = _sensor_for(HeatingDevice("heating-1", "Kitchen", ""), "last_reading_date")
    assert sensor.native_unit_of_measurement is None
    assert sensor.device_class == SensorDeviceClass.TIMESTAMP


def test_timestamp_sensor_keeps_device_class_for_un_allocator():
    """A UN allocator (unit None) must not strip TIMESTAMP either (#5)."""
    sensor = _sensor_for(HeatingDevice("heating-1", "Kitchen", "UN"), "last_reading_date")
    assert sensor.native_unit_of_measurement is None
    assert sensor.device_class == SensorDeviceClass.TIMESTAMP


def test_numeric_heating_sensor_keeps_unit_and_device_class():
    sensor = _sensor_for(HeatingDevice("heating-1", "Kitchen", ""), "heating")
    assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert sensor.device_class == SensorDeviceClass.ENERGY


def test_un_allocator_numeric_sensor_has_no_unit_and_no_device_class():
    """UN heating keeps the 0.11.0 behaviour: no unit, no ENERGY class."""
    sensor = _sensor_for(HeatingDevice("heating-1", "Kitchen", "UN"), "heating")
    assert sensor.native_unit_of_measurement is None
    assert sensor.device_class is None


async def test_sensor_creation_and_state(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test sensors are created and have correct initial states."""
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    heating_device = MOCK_DEVICES["heating-123"]
    expected_value = heating_device.history[-1].reading

    entity_registry = er.async_get(hass)
    entity = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, "heating-123_heating"
    )
    assert entity is not None

    state = hass.states.get(entity)
    assert state is not None
    assert state.state == str(expected_value)


async def test_setup_entry_with_no_devices(
    recorder_mock, caplog, hass, enable_custom_integrations, mock_pycalista
):
    """Test sensor setup when the coordinator has no initial device data."""
    caplog.set_level(logging.DEBUG, logger="custom_components.ista_calista")
    mock_pycalista.get_devices_history.return_value = {}
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # The coordinator runs, but no entities should be created
    assert len(hass.states.async_entity_ids("sensor")) == 0
    assert "No devices in coordinator data. Skipping entity setup." in caplog.text


async def test_sensor_device_properties_no_location(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test fallback device name when location is not provided."""
    mock_pycalista.get_devices_history.return_value = {
        "heating-no-loc-123": MOCK_DEVICE_NO_LOCATION
    }
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, "heating-no-loc-123_heating"
    )
    assert entity_id is not None
    assert hass.states.get(entity_id) is not None

    device_registry = dr.async_get(hass)
    device = device_registry.async_get_device(
        identifiers={(DOMAIN, "heating-no-loc-123")}
    )
    assert device is not None
    assert device.name == "Ista Meter -123"


async def test_sensor_device_generic_model(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test fallback device model for unknown device types."""
    mock_pycalista.get_devices_history.return_value = {
        "generic-dev-000": MOCK_GENERIC_DEVICE
    }
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device_registry = dr.async_get(hass)
    device = device_registry.async_get_device(identifiers={(DOMAIN, "generic-dev-000")})
    assert device is not None
    assert device.model == "Generic Meter"


async def test_sensor_unavailable_when_device_removed(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test that sensors become unavailable when device data is removed."""
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    heating_entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, "heating-123_heating"
    )
    assert heating_entity_id is not None
    assert hass.states.get(heating_entity_id).state != STATE_UNAVAILABLE

    # Remove device data
    mock_pycalista.get_devices_history.return_value = {}
    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Sensor should now be unavailable
    state = hass.states.get(heating_entity_id)
    assert state.state == STATE_UNAVAILABLE


async def test_sensor_unavailable_and_native_value(
    recorder_mock, caplog, hass, enable_custom_integrations, mock_pycalista
):
    """Test sensor state and logging when it becomes unavailable."""
    caplog.set_level(logging.DEBUG, logger="custom_components.ista_calista.sensor")
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    sensor_entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, "heating-123_heating"
    )
    assert hass.states.get(sensor_entity_id).state != STATE_UNAVAILABLE

    # Remove the device from coordinator data to make the sensor unavailable
    coordinator = hass.data[DOMAIN][entry.entry_id]
    del coordinator.data["devices"]["heating-123"]
    coordinator.async_update_listeners()
    await hass.async_block_till_done()

    state = hass.states.get(sensor_entity_id)
    assert state.state == STATE_UNAVAILABLE
    assert "Sensor heating-123_heating is unavailable." in caplog.text


async def test_billed_sensor_creation(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test that IstaBilledDeviceSensor entities are created when billed data is present."""
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    mock_pycalista.get_billed_consumption.return_value = MOCK_BILLED_READINGS

    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, unique_id=MOCK_CONFIG["email"])
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)

    # One billed_reading sensor per device
    for reading in MOCK_BILLED_READINGS:
        unique_id = f"{reading.serial_number}_billed_reading"
        entity_id = entity_registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id is not None, f"Missing billed sensor for {reading.serial_number}"

    # Verify state for heating device
    heating_entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, "heating-123_billed_reading"
    )
    state = hass.states.get(heating_entity_id)
    assert state is not None
    assert state.state == "1080.0"


async def test_account_sensor_creation(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test that IstaAccountSensor is created with invoice data."""
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    mock_pycalista.get_invoice_xls.return_value = MOCK_INVOICES

    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, unique_id=MOCK_CONFIG["email"])
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ACCOUNT_NAMESPACE}_latest_invoice_amount"
    )
    assert entity_id is not None

    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "45.5"


async def test_account_sensor_no_invoices(
    recorder_mock, hass, enable_custom_integrations, mock_pycalista
):
    """Test that IstaAccountSensor state is None when invoices list is empty."""
    mock_pycalista.get_devices_history.return_value = copy.deepcopy(MOCK_DEVICES)
    mock_pycalista.get_invoice_xls.return_value = []

    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, unique_id=MOCK_CONFIG["email"])
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ACCOUNT_NAMESPACE}_latest_invoice_amount"
    )
    assert entity_id is not None

    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
