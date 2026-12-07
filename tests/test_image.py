"""Tests for the brush coverage diagram (zone levels, SVG renderers, image entity)."""

from __future__ import annotations

import asyncio
import math
import re
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from custom_components.oclean_ble.const import (
    AREA_COVERAGE_NORM_THRESHOLD,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DIAGRAM_STYLE_ARCH,
    DIAGRAM_STYLE_RING,
    TOOTH_AREA_NAMES,
    ZONE_LEVEL_COVERED,
    ZONE_LEVEL_NONE,
    ZONE_LEVEL_SHORT,
)
from custom_components.oclean_ble.diagram import (
    render_arch,
    render_coverage_svg,
    render_ring,
    tooth_geometry,
    zone_seconds,
)
from custom_components.oclean_ble.image import OcleanCoverageImage
from custom_components.oclean_ble.models import OcleanDeviceData
from custom_components.oclean_ble.parser import _apply_m18f_metrics, _build_area_stats

# Real session from PR #88 (OCLEANY3MH, zone values in seconds).
GOOD_SESSION = [21, 40, 48, 29, 17, 38, 55, 45]
# Left outer zones rushed (5 s / 4 s), everything else fine; sum = duration = 220.
RUSHED_SESSION = [5, 30, 4, 26, 40, 38, 42, 35]


def _levels(raw: list[int], duration: int) -> dict[str, int]:
    *_rest, levels = _build_area_stats(bytes(raw), share_threshold=AREA_COVERAGE_NORM_THRESHOLD / duration)
    return levels


# ---------------------------------------------------------------------------
# Zone levels (parser)
# ---------------------------------------------------------------------------


class TestZoneLevels:
    def test_levels_match_coverage(self):
        raw = RUSHED_SESSION
        _a, _c, _avg, coverage, levels = _build_area_stats(
            bytes(raw), share_threshold=AREA_COVERAGE_NORM_THRESHOLD / 220
        )
        covered = sum(1 for v in levels.values() if v == ZONE_LEVEL_COVERED)
        assert coverage == round(covered / 8 * 100) == 75

    def test_short_none_and_covered(self):
        raw = [5, 30, 0, 26, 40, 38, 42, 39]
        levels = _levels(raw, sum(raw))
        assert levels["upper_left_out"] == ZONE_LEVEL_SHORT
        assert levels["lower_left_out"] == ZONE_LEVEL_NONE
        assert levels["upper_left_in"] == ZONE_LEVEL_COVERED

    def test_absolute_threshold_path(self):
        *_rest, levels = _build_area_stats(bytes([0, 50, 101, 255, 0, 0, 0, 0]))
        assert [levels[z] for z in TOOTH_AREA_NAMES[:4]] == [
            ZONE_LEVEL_NONE,
            ZONE_LEVEL_SHORT,
            ZONE_LEVEL_COVERED,
            ZONE_LEVEL_COVERED,
        ]

    def test_m18f_record_reports_levels(self):
        record = bytearray(42)
        record[23:31] = bytes(RUSHED_SESSION)
        result: dict = {}
        _apply_m18f_metrics(result, bytes(record), 220, AREA_COVERAGE_NORM_THRESHOLD)
        assert result[DATA_LAST_BRUSH_COVERAGE] == 75
        assert result[DATA_LAST_BRUSH_ZONE_LEVELS]["upper_left_out"] == ZONE_LEVEL_SHORT

    def test_m18f_raw_seconds_path_reports_levels(self):
        record = bytearray(42)
        record[23:31] = bytes([8, 9, 30, 0, 30, 30, 30, 30])
        result: dict = {}
        _apply_m18f_metrics(result, bytes(record), 167, AREA_COVERAGE_NORM_THRESHOLD, raw_area_seconds=True)
        levels = result[DATA_LAST_BRUSH_ZONE_LEVELS]
        assert levels["upper_left_out"] == ZONE_LEVEL_SHORT  # 8 < 9
        assert levels["upper_left_in"] == ZONE_LEVEL_COVERED  # 9 >= 9
        assert levels["lower_left_in"] == ZONE_LEVEL_NONE


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------


def _zone_classes(svg: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for zone, cls in re.findall(r'data-zone="([a-z_]+)"[^>]*class="([sz]\d)', svg):
        found.setdefault(zone, set()).add(cls)
    return found


class TestArch:
    def test_every_zone_drawn_with_its_level(self):
        levels = _levels(RUSHED_SESSION, 220)
        classes = _zone_classes(render_arch(levels))
        assert set(classes) == set(TOOTH_AREA_NAMES)
        for zone, lv in levels.items():
            assert classes[zone] == {f"z{lv}"}

    def test_no_data_draws_grey_arch(self):
        classes = _zone_classes(render_arch(None))
        assert all(c == {"z0"} for c in classes.values())

    @pytest.mark.parametrize("jaw", ["upper", "lower"])
    def test_outer_half_points_away_from_arch_centre(self, jaw):
        """Regression for PR #88: outer zone must colour the outward-facing half."""
        centre_y = 150 if jaw == "upper" else 218  # ellipse centre, rx 112 / ry 122
        for k in range(14):
            x, y, rot, _side = tooth_geometry(jaw, k)
            rad = math.radians(rot)
            outer = (x + math.sin(rad) * 10, y - math.cos(rad) * 10)  # local (0, -10)
            inner = (x - math.sin(rad) * 10, y + math.cos(rad) * 10)  # local (0, +10)
            d_outer = math.hypot(outer[0] - 180, (outer[1] - centre_y) * 112 / 122)
            d_inner = math.hypot(inner[0] - 180, (inner[1] - centre_y) * 112 / 122)
            assert d_outer > d_inner

    def test_mirror_view_left_is_drawn_left(self):
        for jaw in ("upper", "lower"):
            assert tooth_geometry(jaw, 0)[3] == "left"
            assert tooth_geometry(jaw, 0)[0] < 180
            assert tooth_geometry(jaw, 13)[3] == "right"

    def test_upper_jaw_on_top(self):
        assert tooth_geometry("upper", 7)[1] < tooth_geometry("lower", 7)[1]


class TestRing:
    def test_zone_seconds_normalised_to_duration(self):
        areas = dict(zip(TOOTH_AREA_NAMES, [9, 12, 10, 16, 14, 9, 11, 15], strict=True))  # Oclean X slots, sum 96
        secs = zone_seconds(areas, 240)
        assert secs["upper_left_out"] == pytest.approx(22.5)
        assert sum(secs.values()) == pytest.approx(240)

    def test_zone_seconds_without_duration(self):
        assert zone_seconds({"upper_left_out": 3}, None) is None
        assert zone_seconds(dict.fromkeys(TOOTH_AREA_NAMES, 0), 120) is None

    def test_ring_colours_and_centre_count(self):
        levels = _levels(RUSHED_SESSION, 220)
        areas = dict(zip(TOOTH_AREA_NAMES, RUSHED_SESSION, strict=True))
        svg = render_ring(levels, zone_seconds(areas, 220), 220)
        classes = _zone_classes(svg)
        assert classes["upper_left_out"] == {"s1"}
        assert classes["upper_right_out"] == {"s2"}
        assert ">6/8<" in svg
        assert ">3:40<" in svg

    def test_unbrushed_zone_has_no_fill_arc(self):
        raw = [32, 28, 0, 0, 35, 30, 34, 31]
        levels = _levels(raw, 190)
        svg = render_ring(levels, zone_seconds(dict(zip(TOOTH_AREA_NAMES, raw, strict=True)), 190), 190)
        assert "lower_left_out" not in _zone_classes(svg)


class TestDispatch:
    def test_default_is_arch(self):
        assert render_coverage_svg("unknown", None) == render_arch(None)
        assert render_coverage_svg(DIAGRAM_STYLE_ARCH, None) == render_arch(None)

    def test_ring_style(self):
        assert render_coverage_svg(DIAGRAM_STYLE_RING, None).startswith("<svg")
        assert ">0/8<" in render_coverage_svg(DIAGRAM_STYLE_RING, None)

    def test_svg_is_self_contained(self):
        svg = render_coverage_svg(DIAGRAM_STYLE_ARCH, _levels(GOOD_SESSION, 306))
        assert "prefers-color-scheme: dark" in svg
        assert "href" not in svg  # no external assets


# ---------------------------------------------------------------------------
# Image entity
# ---------------------------------------------------------------------------


def _entity(data: dict | None, style: str = DIAGRAM_STYLE_ARCH) -> OcleanCoverageImage:
    coordinator = MagicMock()
    coordinator.data = OcleanDeviceData.from_dict(data) if data is not None else None
    coordinator.last_update_success = True
    return OcleanCoverageImage(MagicMock(), coordinator, "AA:BB:CC:DD:EE:FF", "Oclean", style)


class TestImageEntity:
    def _data(self) -> dict:
        return {
            DATA_LAST_BRUSH_TIME: 1_765_000_000,
            DATA_LAST_BRUSH_DURATION: 220,
            DATA_LAST_BRUSH_AREAS: dict(zip(TOOTH_AREA_NAMES, RUSHED_SESSION, strict=True)),
            DATA_LAST_BRUSH_ZONE_LEVELS: _levels(RUSHED_SESSION, 220),
        }

    def test_ring_entity_has_own_unique_id(self):
        ent = _entity(self._data(), DIAGRAM_STYLE_RING)
        assert ent._attr_unique_id == "AA:BB:CC:DD:EE:FF_brush_coverage_ring"
        assert ent._attr_translation_key == "brush_coverage_ring"

    def test_setup_creates_both_styles(self):
        from custom_components.oclean_ble import image as image_mod

        hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {"mac_address": "AA:BB:CC:DD:EE:FF"}
        coordinator = MagicMock()
        coordinator.data = None
        hass.data = {"oclean_ble": {"e1": coordinator}}
        added = []
        asyncio.run(image_mod.async_setup_entry(hass, entry, added.extend))
        assert sorted(e._attr_unique_id for e in added) == [
            "AA:BB:CC:DD:EE:FF_brush_coverage_diagram",
            "AA:BB:CC:DD:EE:FF_brush_coverage_ring",
        ]

    def test_svg_content_type_and_unique_id(self):
        ent = _entity(self._data())
        assert ent.content_type == "image/svg+xml"
        assert ent._attr_unique_id == "AA:BB:CC:DD:EE:FF_brush_coverage_diagram"

    def test_image_bytes_follow_style(self):
        arch = asyncio.run(_entity(self._data()).async_image())
        ring = asyncio.run(_entity(self._data(), DIAGRAM_STYLE_RING).async_image())
        assert arch.startswith(b"<svg")
        assert ring.startswith(b"<svg")
        assert b"6/8" in ring
        assert b"6/8" not in arch

    def test_last_updated_is_session_time(self):
        ent = _entity(self._data())
        assert ent.image_last_updated == datetime.fromtimestamp(1_765_000_000, tz=UTC)

    def test_unavailable_when_device_has_no_zone_data(self):
        ent = _entity({DATA_LAST_BRUSH_TIME: 1_765_000_000, DATA_LAST_BRUSH_DURATION: 120})
        assert ent.available is False

    def test_available_before_first_session(self):
        assert _entity({}).available is True
