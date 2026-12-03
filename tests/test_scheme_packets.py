"""SetBrushScheme (0206) packet bytes, checked against APK 4.0.8 ``q.x()`` (issue #172).

Presets are written with ``schemeType=1`` and ``hintType`` = the cloud plan's
``toastType``.  ``toastType`` is 1 for every preset except pnum 0 (Standard
Clean, toastType 2), and with ``hintType == 1`` the app puts 32 into the
first byte of every step.  Other hint types use the gear table (1→5 … 12→24).
"""

from __future__ import annotations

from custom_components.oclean_ble.const import OCLEANY3M_SCHEMES, OCLEANY5_SCHEMES
from custom_components.oclean_ble.coordinator import (
    SCHEME_HINT_GEAR_TABLE,
    SCHEME_HINT_PRESET,
    _build_scheme_packets,
    preset_hint_type,
)


def test_preset_braces_clean_uses_hint_byte_32():
    # Braces Clean (pnum 87): 6 × (gear 8, 30 s); app sends 20 08 1e per step.
    _, steps = OCLEANY3M_SCHEMES[87]
    packets = _build_scheme_packets(87, steps, SCHEME_HINT_PRESET)
    assert packets == [
        bytes.fromhex("02065706" + "20081e" * 4 + "2a2b"),
        bytes.fromhex("020b" + "20081e" * 2 + "0005"),
    ]


def test_preset_after_sweets_single_packet():
    _, steps = OCLEANY3M_SCHEMES[82]
    assert _build_scheme_packets(82, steps, SCHEME_HINT_PRESET) == [
        bytes.fromhex("02065204" + "20121e20121e200c1e200c1e" + "0005")
    ]


def test_standard_clean_keeps_gear_table():
    # pnum 0 has toastType 2 -> gear table (gear 2 -> 6), unchanged.
    _, steps = OCLEANY3M_SCHEMES[0]
    assert _build_scheme_packets(0, steps, SCHEME_HINT_GEAR_TABLE) == [
        bytes.fromhex("02060004" + "06021e" * 4 + "0005")
    ]


def test_gear_table_is_default():
    assert _build_scheme_packets(230, [(8, 30), (20, 30)]) == [bytes.fromhex("0206e60214081e00141e0005")]


def test_preset_hint_type_per_pnum():
    assert preset_hint_type(0) == SCHEME_HINT_GEAR_TABLE
    for pnum in [*OCLEANY3M_SCHEMES, *OCLEANY5_SCHEMES]:
        if pnum:
            assert preset_hint_type(pnum) == SCHEME_HINT_PRESET
