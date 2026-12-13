"""Number entities for the Oclean Toothbrush integration."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    BRUSH_HEAD_MAX_MINUTES_MAX,
    BRUSH_HEAD_MAX_MINUTES_MIN,
    CONF_DEVICE_NAME,
    CONF_MAC_ADDRESS,
    DOMAIN,
)
from .coordinator import OcleanCoordinator
from .entity import OcleanEntity
from .protocol import supports_brush_head_max

# The toothbrush accepts only ONE GATT connection at a time; serialise entity
# actions so two concurrent writes cannot race for the single BLE slot.
PARALLEL_UPDATES = 1

NUMBER_DESCRIPTIONS: tuple[NumberEntityDescription, ...] = (
    NumberEntityDescription(
        key="brush_head_max_days",
        name="Brush Head Lifetime",
        icon="mdi:toothbrush",
        native_min_value=BRUSH_HEAD_MAX_MINUTES_MIN,
        native_max_value=BRUSH_HEAD_MAX_MINUTES_MAX,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Oclean number entities."""
    coordinator: OcleanCoordinator = hass.data[DOMAIN][entry.entry_id]
    mac = entry.data[CONF_MAC_ADDRESS]
    device_name = entry.data.get(CONF_DEVICE_NAME, "Oclean")
    async_add_entities(OcleanNumber(coordinator, description, mac, device_name) for description in NUMBER_DESCRIPTIONS)


class OcleanNumber(OcleanEntity, NumberEntity):
    """Oclean number entity for numeric device settings.

    State is stored persistently in the coordinator; _attr_assumed_state
    signals that write-only commands cannot be confirmed by the device.
    """

    _attr_assumed_state = True

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        description: NumberEntityDescription,
        mac: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Unavailable on models without a 0217 command (Air 1 family)."""
        if not super().available:
            return False
        return supports_brush_head_max(self.coordinator.data.model_id)

    @property
    def native_value(self) -> int | None:
        if self.entity_description.key == "brush_head_max_days":
            v = self.coordinator.brush_head_max_minutes
            return int(v) if v is not None else None
        return None

    async def async_set_native_value(self, value: float) -> None:
        if self.entity_description.key == "brush_head_max_days":
            await self.coordinator.async_set_brush_head_max_minutes(int(value))
