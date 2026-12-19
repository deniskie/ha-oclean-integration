"""Stateful fake Oclean brush: the APK 4.0.8 command table over GATT writes.

``handle_write`` mirrors what the real brush does with a write to fbb85/fbb89
and returns the notifications it would send, in delivery order. Writes are
logged with an outcome so tests can assert that the coordinator never sends a
command to the wrong characteristic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from custom_components.oclean_ble.const import (
    DIS_HW_REV_UUID,
    DIS_MODEL_UUID,
    DIS_SW_REV_UUID,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SEND_BRUSH_CMD_UUID,
    WRITE_CHAR_UUID,
)
from tests.fake_brush.profiles import DeviceProfile
from tests.fake_brush.records import PACKET_SIZE, ClockState, Session, encode_record, packetize_0307

_OK = b"OK"  # 4f4b
_BATTERY_INDEX = 5  # 2-byte 0303 prefix + payload byte 3 (parser._parse_state_response)
_HEADER_DATA_OFFSET = 7  # 0307 *B# + 2-byte count

# Every other 02xx literal in the Y3PB handler (APK 4.0.8 g/g.java); anything else is "unknown".
_APK_SETTINGS_02XX = frozenset(
    bytes.fromhex(h)
    for h in (
        "0209",
        "020d",
        "020f",
        "0211",
        "0212",
        "0213",
        "0216",
        "0217",
        "0222",
        "0223",
        "0224",
        "0225",
        "0226",
        "0227",
        "0228",
        "0230",
    )
)

Outcome = Literal["handled", "misrouted", "unknown", "ignored"]
Reply = tuple[str, bytes]


@dataclass
class LoggedWrite:
    uuid: str
    data: bytes
    outcome: Outcome


class FakeOcleanBrush:
    """One brush: profile, clock, stored sessions, battery."""

    def __init__(
        self,
        profile: DeviceProfile,
        *,
        battery: int = 80,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.profile = profile
        self.battery = battery
        self.clock: ClockState = profile.start_clock
        self.sessions: list[Session] = []
        self.command_log: list[LoggedWrite] = []
        self._now = now
        self._stale = bytes(PACKET_SIZE)
        self.head_reset_reply: bytes | None = _OK  # None: the brush does not answer 020F
        # Host GATT cache without fbb89/fbb90 for the next N connections (issue #216).
        self.stale_gatt_connections = 0

    def take_missing_chars(self) -> frozenset[str]:
        """Characteristics the host cache lacks on the connection being opened."""
        if self.stale_gatt_connections <= 0:
            return frozenset()
        self.stale_gatt_connections -= 1
        return frozenset({SEND_BRUSH_CMD_UUID, RECEIVE_BRUSH_UUID})

    # -- user actions -------------------------------------------------------

    def brush(
        self,
        *,
        duration: int,
        score: int | None = None,
        areas: tuple[int, ...] | None = None,
        pnum: int = 0,
        short: bool = False,
    ) -> Session:
        session = Session(
            when=self._now(),
            duration=duration,
            score=score,
            areas=areas,
            pnum=pnum,
            short=short,
            clock=self.clock,
        )
        self.sessions.append(session)
        return session

    def disconnect(self) -> None:
        """BLE link dropped. OCLEANY3PB forgets the calibrated clock (#155)."""
        if not self.profile.keeps_clock_across_connections:
            self.clock = ClockState.NEVER_SET

    # -- GATT ---------------------------------------------------------------

    def dis(self, uuid: str) -> bytes | None:
        values = {
            DIS_MODEL_UUID: self.profile.model_id,
            DIS_HW_REV_UUID: self.profile.hw_revision,
            DIS_SW_REV_UUID: self.profile.sw_version,
        }
        value = values.get(uuid)
        return None if value is None else value.encode("latin-1")

    def handle_write(self, uuid: str, data: bytes) -> list[Reply]:
        expected, handler = self._route(data)
        if handler is None:
            return self._log(uuid, data, "unknown", [])
        if uuid != expected:
            return self._log(uuid, data, "misrouted", [])
        outcome, replies = handler(data)
        return self._log(uuid, data, outcome, replies)

    # -- internals ----------------------------------------------------------

    def _log(self, uuid: str, data: bytes, outcome: Outcome, replies: list[Reply]) -> list[Reply]:
        self.command_log.append(LoggedWrite(uuid, bytes(data), outcome))
        return replies

    def _route(self, data: bytes) -> tuple[str | None, Callable[[bytes], tuple[Outcome, list[Reply]]] | None]:
        """Longest-prefix match on the command table, then the APK's list of settings writes."""
        table: list[tuple[bytes, str, Callable[[bytes], tuple[Outcome, list[Reply]]]]] = [
            (b"\x03\x02\x01", WRITE_CHAR_UUID, self._on_030201),
            (b"\x03\x07", SEND_BRUSH_CMD_UUID, self._on_0307),
            (b"\x03\x03", WRITE_CHAR_UUID, self._on_0303),
            (b"\x02\x01", WRITE_CHAR_UUID, self._on_0201),
            (b"\x02\x0e", WRITE_CHAR_UUID, self._on_020e),
            (b"\x02\x02", WRITE_CHAR_UUID, self._on_0202),
            (b"\x02\x0f", WRITE_CHAR_UUID, self._on_020f),
        ]
        for prefix, char, handler in table:
            if data.startswith(prefix):
                return char, handler
        if data[:2] in _APK_SETTINGS_02XX:
            return WRITE_CHAR_UUID, self._on_setting
        return None, None

    def _encode(self, session: Session) -> bytes:
        """The date bytes were written when the session was stored; calibration does not rewrite them."""
        return encode_record(session, session.clock or self.clock)

    def _ack(self, prefix: bytes) -> Reply:
        return (READ_NOTIFY_CHAR_UUID, prefix + _OK)

    def _on_0201(self, data: bytes) -> tuple[Outcome, list[Reply]]:
        if self.profile.ignores_0201:
            return "ignored", [self._ack(data[:2])]
        self.clock = ClockState.FULL
        return "handled", [self._ack(data[:2])]

    def _on_020e(self, data: bytes) -> tuple[Outcome, list[Reply]]:
        if not self.profile.accepts_020e:
            return "ignored", []  # TYPE1 handlers have no 020E reply
        self.clock = ClockState.FULL
        return "handled", [self._ack(data[:2])]

    def _on_0202(self, data: bytes) -> tuple[Outcome, list[Reply]]:
        if self.sessions:
            last = self._encode(self.sessions[-1])
            self._stale = bytes(_HEADER_DATA_OFFSET) + last[: PACKET_SIZE - _HEADER_DATA_OFFSET]
        self.sessions.clear()
        return "handled", [self._ack(data[:2])]

    def _on_020f(self, data: bytes) -> tuple[Outcome, list[Reply]]:
        if self.head_reset_reply is None:
            return "handled", []
        return "handled", [(READ_NOTIFY_CHAR_UUID, data[:2] + self.head_reset_reply)]

    def _on_setting(self, data: bytes) -> tuple[Outcome, list[Reply]]:
        return "handled", [self._ack(data[:2])]

    def _on_0303(self, _data: bytes) -> tuple[Outcome, list[Reply]]:
        frame = bytearray(self.profile.state_frame)
        frame[_BATTERY_INDEX] = self.battery & 0xFF
        return "handled", [(READ_NOTIFY_CHAR_UUID, bytes(frame))]

    def _on_030201(self, _data: bytes) -> tuple[Outcome, list[Reply]]:
        if not self.profile.settings_packets:
            return "handled", []
        return "handled", [(READ_NOTIFY_CHAR_UUID, p) for p in self.profile.settings_packets]

    def _on_0307(self, _data: bytes) -> tuple[Outcome, list[Reply]]:
        records = [self._encode(s) for s in self.sessions]
        reply_uuid = RECEIVE_BRUSH_UUID if self.profile.has_receive_brush else READ_NOTIFY_CHAR_UUID
        return "handled", [(reply_uuid, p) for p in packetize_0307(records, stale=self._stale)]
