"""Device profiles of the fake brush: every behaviour must name its source."""

from __future__ import annotations

import pytest

from tests.fake_brush.profiles import PROFILES
from tests.fake_brush.records import ClockState


def test_eight_models():
    assert set(PROFILES) == {
        "OCLEANY3M",
        "OCLEANY3",
        "OCLEANY3P",
        "OCLEANY3MH",
        "OCLEANY3PB",
        "OCLEANX20",
        "OCLEANA1",
        "OCLEANY5",
    }


@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_profile_key_matches_model_id(p):
    assert PROFILES[p.model_id] is p


@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_every_behaviour_has_a_source(p):
    assert set(p.sources) >= {
        "start_clock",
        "ignores_0201",
        "accepts_020e",
        "keeps_clock",
        "state_frame",
        "settings_frame",
    }
    assert all(v for v in p.sources.values())


@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_state_frame_shape(p):
    # battery is payload byte 3 (parser._parse_state_response) -> frame byte 5
    assert p.state_frame[:2] == b"\x03\x03"
    assert len(p.state_frame) >= 6


@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_status_is_known(p):
    assert p.status in {"verified", "partial", "assumed"}


def test_y3pb_quirks():
    p = PROFILES["OCLEANY3PB"]
    # APK 4.0.8 g/g.java: 0201 is the only clock command, 020E does not exist (#155)
    assert not p.ignores_0201
    assert not p.accepts_020e
    assert not p.keeps_clock_across_connections
    assert p.start_clock is ClockState.NEVER_SET
    # 0302 is a two-packet '#' frame; only the second packet was posted in #155
    assert p.settings_packets[0][:4] == bytes.fromhex("03022324")
    assert p.settings_packets[1] == bytes.fromhex("03021a0c0207252700010f00f00046005f040001")


def test_only_y3pb_has_y3pb_quirks():
    others = [p for p in PROFILES.values() if p.model_id != "OCLEANY3PB"]
    assert not any(p.ignores_0201 or p.accepts_020e or not p.keeps_clock_across_connections for p in others)


def test_y3_and_y3p_start_without_year():
    assert PROFILES["OCLEANY3"].start_clock is ClockState.NO_YEAR
    assert PROFILES["OCLEANY3P"].start_clock is ClockState.NO_YEAR


def test_a1_has_no_receive_brush_and_no_cccd():
    p = PROFILES["OCLEANA1"]
    assert not p.has_receive_brush
    assert not p.fbb86_has_cccd
    assert p.status == "assumed"


def test_maintainers_y3m_dis():
    p = PROFILES["OCLEANY3M"]
    assert (p.hw_revision, p.sw_version) == ("Rev.D", "1.0.0.20")
