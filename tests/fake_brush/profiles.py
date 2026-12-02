"""Per-model profiles of the fake brush.

Each behaviour cites its source: an APK 4.0.8 location, a ``logs/<file>:<line>``
capture or a GitHub issue, or the literal ``"assumed"`` when nothing confirms it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from tests.fake_brush.records import ClockState

_Y3P_STATE = bytes.fromhex("0303020f05370200")  # logs/20260316_#49_McGiverGim_oclean_ble.log:28
_Y3MH_STATE = bytes.fromhex("0303020e461b0100")  # logs/20260311_#19_NicGray78_v2.log:7
_X20_STATE = bytes.fromhex("0303020ff260")  # logs/20260309_#37_merlin_X20_oclean_ble.log:23
_Y3PB_SETTINGS = (
    bytes.fromhex("03022324") + bytes(16),  # assumed: first packet was not posted
    bytes.fromhex("03021a0c0207252700010f00f00046005f040001"),  # issue #155 comment (07:37)
)

_SRC_0201 = "issue #155: Y3MH accepts 0201; other TYPE1 models assumed"
_SRC_020E_NO = "assumed (020E is the TYPE0 command; no TYPE1 capture shows it acting)"
_SRC_KEEPS_CLOCK = "full/no-year records carry dated sessions across polls (logs/)"


@dataclass(frozen=True)
class DeviceProfile:
    model_id: str
    hw_revision: str
    sw_version: str
    status: Literal["verified", "partial", "assumed"]
    start_clock: ClockState
    ignores_0201: bool
    accepts_020e: bool
    has_receive_brush: bool
    fbb86_has_cccd: bool
    keeps_clock_across_connections: bool
    state_frame: bytes
    settings_packets: tuple[bytes, ...]  # the '#'-framed 0302 reply, one entry per notification
    sources: dict[str, str] = field(default_factory=dict)


def _type1(
    model_id: str,
    *,
    hw: str,
    sw: str,
    status: Literal["verified", "partial", "assumed"],
    start_clock: ClockState,
    state_frame: bytes,
    sources: dict[str, str],
) -> DeviceProfile:
    base = {
        "ignores_0201": _SRC_0201,
        "accepts_020e": _SRC_020E_NO,
        "keeps_clock": _SRC_KEEPS_CLOCK,
        "settings_frame": "no capture (no reply modelled)",
    }
    return DeviceProfile(
        model_id=model_id,
        hw_revision=hw,
        sw_version=sw,
        status=status,
        start_clock=start_clock,
        ignores_0201=False,
        accepts_020e=False,
        has_receive_brush=True,
        fbb86_has_cccd=True,
        keeps_clock_across_connections=True,
        state_frame=state_frame,
        settings_packets=(),
        sources={**base, **sources},
    )


PROFILES: dict[str, DeviceProfile] = {
    p.model_id: p
    for p in (
        _type1(
            "OCLEANY3M",
            hw="Rev.D",
            sw="1.0.0.20",
            status="verified",
            start_clock=ClockState.FULL,
            state_frame=_Y3MH_STATE,
            sources={
                "start_clock": "logs/oclean_ble.log:66 (year byte 0x1a)",
                "state_frame": "assumed (borrowed from Y3MH, logs/20260311_#19_NicGray78_v2.log:7)",
                "dis": "maintainer's device (HA device registry)",
            },
        ),
        _type1(
            "OCLEANY3",
            hw="Rev.D",
            sw="1.0.0.23",
            status="verified",
            start_clock=ClockState.NO_YEAR,
            state_frame=_Y3P_STATE,
            sources={
                "start_clock": "logs/20260616_#109_McGiverGim_OCLEANY3_wrong_areas.md (year byte 0x00)",
                "state_frame": "assumed (borrowed from Y3P, logs/20260316_#49_McGiverGim_oclean_ble.log:28)",
                "dis": "logs/20260310_#49_McGiverGim_oclean_ble.log",
            },
        ),
        _type1(
            "OCLEANY3P",
            hw="Rev.D",
            sw="1.0.0.41",
            status="verified",
            start_clock=ClockState.NO_YEAR,
            state_frame=_Y3P_STATE,
            sources={
                "start_clock": "logs/20260316_#49_McGiverGim_oclean_ble.log:33 (year byte 0x00)",
                "state_frame": "logs/20260316_#49_McGiverGim_oclean_ble.log:28",
                "dis": "logs/20260316_#49_McGiverGim_oclean_ble.log",
            },
        ),
        _type1(
            "OCLEANY3MH",
            hw="assumed",
            sw="1.0.0.3",
            status="verified",
            start_clock=ClockState.FULL,
            state_frame=_Y3MH_STATE,
            sources={
                "start_clock": "logs/20260311_#19_NicGray78_v2.log:12 (year byte 0x1a)",
                "state_frame": "logs/20260311_#19_NicGray78_v2.log:7",
                "dis": "logs/20260311_#19_NicGray78_v2.log (hw logged as 'HH..' with control bytes)",
            },
        ),
        DeviceProfile(
            model_id="OCLEANY3PB",
            hw_revision="HH\x00\x03\x00\x04",
            sw_version="1.0.2.5",
            status="partial",
            start_clock=ClockState.NEVER_SET,
            ignores_0201=False,
            accepts_020e=False,
            has_receive_brush=True,
            fbb86_has_cccd=True,
            keeps_clock_across_connections=False,
            state_frame=_Y3P_STATE,
            settings_packets=_Y3PB_SETTINGS,
            sources={
                "start_clock": "issue #155: records 00 00 02 00 09 1f (year 0, month 0)",
                "ignores_0201": "APK 4.0.8 g/g.java:137-151 — 0201 is the only clock command; "
                "#155 (2026-12-02 08:59): 0302 shows the calibrated time in the same poll",
                "accepts_020e": "APK 4.0.8 g/g.java has no 020E (not sent, not in its reply switch)",
                "keeps_clock": "#155 (2026-12-02 08:59): sessions brushed between polls stored with month=0",
                "state_frame": "assumed (borrowed from Y3P)",
                "settings_frame": "issue #155 comment, 0302 reply at 07:37 (second packet); "
                "first packet assumed: '#' + length 0x24 + 16 zero bytes",
                "dis": "logs/155/oclean_y3pb_debug.log (sw 1.0.2.5, hw HH 00 03 00 04)",
            },
        ),
        _type1(
            "OCLEANX20",
            hw="assumed",
            sw="0.0.3.9",
            status="partial",
            start_clock=ClockState.FULL,
            state_frame=_X20_STATE,
            sources={
                "start_clock": "assumed (only count=0 streams captured)",
                "state_frame": "logs/20260309_#37_merlin_X20_oclean_ble.log:23",
                "dis": "logs/20260309_#37_merlin_X20_oclean_ble.log (hw logged as 'HH\\x00')",
            },
        ),
        DeviceProfile(
            model_id="OCLEANA1",
            hw_revision="Rev.D",
            sw_version="1.0.0.4",
            status="assumed",
            start_clock=ClockState.FULL,
            ignores_0201=False,
            accepts_020e=False,
            has_receive_brush=False,
            fbb86_has_cccd=False,
            keeps_clock_across_connections=True,
            state_frame=_Y3MH_STATE,
            settings_packets=(),
            sources={
                "start_clock": "assumed (no A1 session capture)",
                "ignores_0201": "assumed",
                "accepts_020e": "assumed",
                "keeps_clock": "assumed",
                "state_frame": "assumed (borrowed from Y3MH)",
                "settings_frame": "no capture",
                "has_receive_brush": "CLAUDE.md: fbb86 READ, no fbb90 session push captured",
                "fbb86_has_cccd": "CLAUDE.md: OCLEANA1 fbb86 has no CCCD",
                "dis": "logs/oclean_ble_air1_issue7.log",
            },
        ),
        _type1(
            "OCLEANY5",
            hw="assumed",
            sw="assumed",
            status="assumed",
            start_clock=ClockState.FULL,
            state_frame=_Y3MH_STATE,
            sources={
                "start_clock": "assumed (scanner log only)",
                "state_frame": "assumed (borrowed from Y3MH)",
                "dis": "assumed",
            },
        ),
    )
}
