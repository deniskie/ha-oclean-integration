"""Binary sensor entities for the Oclean Toothbrush integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICE_NAME, CONF_MAC_ADDRESS, DATA_CHARGING, DOMAIN
from .coordinator import OcleanCoordinator
from .entity import OcleanEntity

# Read-only; the coordinator does all BLE work.
PARALLEL_UPDATES = 0

BINARY_SENSOR_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = (
    # 0303 STATE byte 0: 0x01 on the charger, 0x02 off it. Updated per poll only.
    BinarySensorEntityDescription(
        key=DATA_CHARGING,
        translation_key=DATA_CHARGING,
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Oclean binary sensor entities."""
    coordinator: OcleanCoordinator = hass.data[DOMAIN][entry.entry_id]
    mac = entry.data[CONF_MAC_ADDRESS]
    device_name = entry.data.get(CONF_DEVICE_NAME, "Oclean")
    async_add_entities(
        OcleanBinarySensor(coordinator, description, mac, device_name) for description in BINARY_SENSOR_DESCRIPTIONS
    )


class OcleanBinarySensor(OcleanEntity, BinarySensorEntity):
    """Boolean value from the coordinator snapshot; None (unknown) when not reported."""

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        description: BinarySensorEntityDescription,
        mac: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self.entity_description.key)
