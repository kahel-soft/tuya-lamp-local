"""Test setup: mock homeassistant modules so tests can run in standalone python."""
import sys
from unittest.mock import MagicMock
from enum import IntFlag, StrEnum
from typing import Generic, TypeVar

T = TypeVar("T")

# Create mock homeassistant package
ha = MagicMock()
sys.modules["homeassistant"] = ha
sys.modules["homeassistant.core"] = MagicMock()
sys.modules["homeassistant.config_entries"] = MagicMock()
sys.modules["homeassistant.exceptions"] = MagicMock()
sys.modules["homeassistant.helpers"] = MagicMock()
sys.modules["homeassistant.helpers.update_coordinator"] = MagicMock()


class HomeAssistantError(Exception):
    pass


sys.modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError


class UpdateFailed(Exception):
    pass


class DataUpdateCoordinator(Generic[T]):
    def __init__(self, hass, logger, name, update_interval):
        self.hass = hass
        self.logger = logger
        self.name = name
        self.update_interval = update_interval
        self.data = {}
        self._listeners = []

    def async_set_updated_data(self, data):
        self.data = data
        for cb in list(self._listeners):
            cb()

    def async_add_listener(self, cb):
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)


class CoordinatorEntity(Generic[T]):
    def __init__(self, coordinator):
        self.coordinator = coordinator


class RestoreEntity:
    async def async_added_to_hass(self):
        return None

    async def async_get_last_state(self):
        return None


sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed = UpdateFailed
sys.modules["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = DataUpdateCoordinator
sys.modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity

ha_restore = MagicMock()
ha_restore.RestoreEntity = RestoreEntity
sys.modules["homeassistant.helpers.restore_state"] = ha_restore

# Mock const
ha_const = MagicMock()


class EntityCategory(StrEnum):
    CONFIG = "config"
    DIAGNOSTIC = "diagnostic"


class Platform(StrEnum):
    LIGHT = "light"
    SWITCH = "switch"
    SENSOR = "sensor"
    SELECT = "select"
    NUMBER = "number"


class UnitOfTime(StrEnum):
    SECONDS = "s"


class UnitOfPower(StrEnum):
    WATT = "W"


class UnitOfElectricPotential(StrEnum):
    VOLT = "V"


class UnitOfElectricCurrent(StrEnum):
    MILLIAMPERE = "mA"


class UnitOfEnergy(StrEnum):
    KILO_WATT_HOUR = "kWh"


ha_const.EntityCategory = EntityCategory
ha_const.Platform = Platform
ha_const.STATE_ON = "on"
ha_const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"
ha_const.UnitOfPower = UnitOfPower
ha_const.UnitOfElectricPotential = UnitOfElectricPotential
ha_const.UnitOfElectricCurrent = UnitOfElectricCurrent
ha_const.UnitOfEnergy = UnitOfEnergy
ha_const.UnitOfTime = UnitOfTime
sys.modules["homeassistant.const"] = ha_const

# Mock components
sys.modules["homeassistant.components"] = MagicMock()

# Light platform
ha_light = MagicMock()


class ColorMode(StrEnum):
    ONOFF = "onoff"
    BRIGHTNESS = "brightness"
    COLOR_TEMP = "color_temp"
    HS = "hs"
    RGB = "rgb"
    WHITE = "white"


class LightEntityFeature(IntFlag):
    EFFECT = 4
    FLASH = 8
    TRANSITION = 32


ha_light.ColorMode = ColorMode
ha_light.LightEntity = object
ha_light.LightEntityFeature = LightEntityFeature
ha_light.ATTR_BRIGHTNESS = "brightness"
ha_light.ATTR_COLOR_TEMP_KELVIN = "color_temp_kelvin"
ha_light.ATTR_EFFECT = "effect"
ha_light.ATTR_HS_COLOR = "hs_color"
ha_light.ATTR_RGB_COLOR = "rgb_color"
ha_light.ATTR_TRANSITION = "transition"
ha_light.ATTR_WHITE = "white"
ha_light.EFFECT_OFF = "off"
sys.modules["homeassistant.components.light"] = ha_light

# Switch platform
ha_switch = MagicMock()


class SwitchDeviceClass(StrEnum):
    OUTLET = "outlet"
    SWITCH = "switch"


ha_switch.SwitchDeviceClass = SwitchDeviceClass
ha_switch.SwitchEntity = object
sys.modules["homeassistant.components.switch"] = ha_switch

# Sensor platform
ha_sensor = MagicMock()


class SensorDeviceClass(StrEnum):
    POWER = "power"
    VOLTAGE = "voltage"
    CURRENT = "current"
    ENERGY = "energy"


class SensorStateClass(StrEnum):
    MEASUREMENT = "measurement"
    TOTAL_INCREASING = "total_increasing"


ha_sensor.SensorDeviceClass = SensorDeviceClass
ha_sensor.SensorStateClass = SensorStateClass
ha_sensor.SensorEntity = object
sys.modules["homeassistant.components.sensor"] = ha_sensor

# Select platform
ha_select = MagicMock()
ha_select.SelectEntity = object
sys.modules["homeassistant.components.select"] = ha_select

# Number platform
ha_number = MagicMock()


class NumberMode(StrEnum):
    AUTO = "auto"
    BOX = "box"
    SLIDER = "slider"


ha_number.NumberEntity = object
ha_number.NumberMode = NumberMode
sys.modules["homeassistant.components.number"] = ha_number

# Diagnostics
ha_diag = MagicMock()
ha_diag.REDACTED = "**REDACTED**"
sys.modules["homeassistant.components.diagnostics"] = ha_diag

sys.modules["homeassistant.helpers.device_registry"] = MagicMock()
sys.modules["homeassistant.helpers.entity_registry"] = MagicMock()
sys.modules["homeassistant.helpers.entity_platform"] = MagicMock()
sys.modules["homeassistant.helpers.config_validation"] = MagicMock()
sys.modules["homeassistant.helpers.storage"] = MagicMock()
sys.modules["homeassistant.helpers.selector"] = MagicMock()
sys.modules["homeassistant.data_entry_flow"] = MagicMock()

if "voluptuous" not in sys.modules:
    try:
        import voluptuous  # noqa: F401
    except ImportError:
        vol_mock = MagicMock()
        vol_mock.Schema = lambda x: x
        vol_mock.Required = lambda k, default=None: k
        vol_mock.Optional = lambda k, default=None: k
        vol_mock.Coerce = lambda t: t
        vol_mock.In = lambda choices: choices
        vol_mock.All = lambda *args: args
        vol_mock.Range = lambda **kwargs: kwargs
        sys.modules["voluptuous"] = vol_mock
