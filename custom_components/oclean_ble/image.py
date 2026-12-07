"""Brush coverage image entity for the Oclean BLE integration.

Renders an SVG diagram of the last session's zone coverage. The style (tooth
arch or zone ring) is chosen in the options flow (``CONF_DIAGRAM_STYLE``). The
zone colours come from ``DATA_LAST_BRUSH_ZONE_LEVELS``, which the parser fills
with the same rule as the coverage sensor. See ``diagram.py`` for the drawing.
"""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_DEVICE_NAME,
    CONF_DIAGRAM_STYLE,
    CONF_MAC_ADDRESS,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DEFAULT_DIAGRAM_STYLE,
    DIAGRAM_STYLES,
    DOMAIN,
)
from .coordinator import OcleanCoordinator
from .diagram import render_coverage_svg
from .entity import OcleanEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Oclean brush coverage image."""
    coordinator: OcleanCoordinator = hass.data[DOMAIN][entry.entry_id]
    style = entry.options.get(CONF_DIAGRAM_STYLE, DEFAULT_DIAGRAM_STYLE)
    if style not in DIAGRAM_STYLES:
        style = DEFAULT_DIAGRAM_STYLE
    async_add_entities(
        [
            OcleanCoverageImage(
                hass,
                coordinator,
                entry.data[CONF_MAC_ADDRESS],
                entry.data.get(CONF_DEVICE_NAME, "Oclean"),
                style,
            )
        ]
    )


class OcleanCoverageImage(OcleanEntity, ImageEntity):
    """SVG diagram of the zones brushed in the last session."""

    _attr_translation_key = "brush_coverage_diagram"
    _attr_content_type = "image/svg+xml"

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: OcleanCoordinator,
        mac: str,
        device_name: str,
        style: str,
    ) -> None:
        OcleanEntity.__init__(self, coordinator, mac, device_name, "brush_coverage_diagram")
        ImageEntity.__init__(self, hass)
        self._style = style
        self._attr_image_last_updated = self._session_datetime()

    def _levels(self) -> dict[str, int] | None:
        data = self.coordinator.data
        levels = data.get(DATA_LAST_BRUSH_ZONE_LEVELS) if data is not None else None
        return levels if isinstance(levels, dict) else None

    def _session_datetime(self) -> datetime | None:
        data = self.coordinator.data
        ts = data.get(DATA_LAST_BRUSH_TIME) if data is not None else None
        return datetime.fromtimestamp(ts, tz=UTC) if isinstance(ts, int | float) else None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Bump the image timestamp when a new session arrives (refreshes the URL token)."""
        session_dt = self._session_datetime()
        if session_dt is not None and session_dt != self._attr_image_last_updated:
            self._attr_image_last_updated = session_dt
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        """Unavailable on devices that never report per-zone data."""
        return self._session_field_available(self._levels())

    def render(self) -> bytes:
        """Return the SVG for the current coordinator data."""
        data = self.coordinator.data
        areas = data.get(DATA_LAST_BRUSH_AREAS) if data is not None else None
        duration = data.get(DATA_LAST_BRUSH_DURATION) if data is not None else None
        svg = render_coverage_svg(
            self._style,
            self._levels(),
            areas if isinstance(areas, dict) else None,
            duration if isinstance(duration, int) else None,
        )
        return svg.encode()

    async def async_image(self) -> bytes | None:
        """Return the rendered SVG bytes."""
        return self.render()
