"""Real 0307 *B# notification streams copied verbatim from logs/.

Each entry is the exact sequence of `notification raw:` payloads of one poll
(header packet first). Line numbers refer to the log file named above each list.
"""

from __future__ import annotations

STREAMS: dict[str, list[bytes]] = {
    # logs/20260316_#49_McGiverGim_oclean_ble.log:33-84 (OCLEANY3P, poll 2026-03-15 23:53:41)
    "y3p_no_year_17": [
        bytes.fromhex("03072a4223001100081b00212800007800780000"),  # line 33
        bytes.fromhex("021f00000f000f211123010d120f010f0f120000"),  # line 39
        bytes.fromhex("5100ffffffffffffff00081c003b370000780078"),  # line 41
        bytes.fromhex("0001041e00000f00161a191b06100b0f06100c0f"),  # line 43
        bytes.fromhex("00006200ffffffffffffff00081d002618000078"),  # line 45
        bytes.fromhex("00780000061d00000f000d231024010b1211010e"),  # line 47
        bytes.fromhex("0f1300005200ffffffffffffff00081e002b3b00"),  # line 49
        bytes.fromhex("0078007806000b1d00000f00161f141b070f100f"),  # line 51
        bytes.fromhex("03100e0a00005900ffffffffffffff00081f0003"),  # line 53
        bytes.fromhex("2700007800780200022100000f001818191b0a0d"),  # line 55
        bytes.fromhex("0f070f090d0e00006400ffffffffffffff000901"),  # line 57
        bytes.fromhex("01163200007800780000071c00000f00141b161f"),  # line 59
        bytes.fromhex("050f0f0b060f0f0e00006300ffffffffffffff00"),  # line 61
        bytes.fromhex("090200252700007800780300032000000f00151b"),  # line 63
        bytes.fromhex("171d060f110a05110c0d00006300ffffffffffff"),  # line 65
        bytes.fromhex("ff00090300380b00007800780000041e00000f00"),  # line 67
        bytes.fromhex("131d171d040b0e0f080f0e0f00006300ffffffff"),  # line 70
        bytes.fromhex("ffffff000906002a0800007800780000041e0000"),  # line 72
        bytes.fromhex("0f00111f161e030b100f06100f0f00005b00ffff"),  # line 74
        bytes.fromhex("ffffffffff000907011c1300007800780001071b"),  # line 76
        bytes.fromhex("00000f001320151c040e0f0f060f0f0c00006400"),  # line 78
        bytes.fromhex("ffffffffffffff000908011c1800007800780000"),  # line 80
        bytes.fromhex("041e00000f00121f181b040e100f08100d0b0000"),  # line 82
        bytes.fromhex("6300ffffffffffffff000909002a0f0000780078"),  # line 84
    ],
    # logs/20260318_#49_McGiverGim_comment12_working_after_app_sync.log:9-17 (OCLEANY3P, poll 2026-03-18 13:34:05)
    "y3p_full_1": [
        bytes.fromhex("03072a422300011a03120d2109000078000b6400"),  # line 9
        bytes.fromhex("000000000f001d38010e0f0d261001000d010000"),  # line 15
        bytes.fromhex("0100ffffffffffffff000000032c2d0000780078"),  # line 17
    ],
    # logs/oclean_ble.log:66-74 (OCLEANY3M, poll 2026-03-21 23:29:42)
    "y3m_full_1": [
        bytes.fromhex("03072a422300011a0315171a1300009600960804"),  # line 66
        bytes.fromhex("550000000f001b171c160f09100708130b0b0000"),  # line 72
        bytes.fromhex("6200ffffffffffffff1a021a170e234c00960096"),  # line 74
    ],
    # logs/20260311_#19_NicGray78_v2.log:12-20 (OCLEANY3MH, poll 2026-03-11 20:08:22)
    "y3mh_full_1": [
        bytes.fromhex("03072a422300011a030b14021700007800780514"),  # line 12
        bytes.fromhex("4b0000001f00000000001c14190c0a0a0a000000"),  # line 17
        bytes.fromhex("5b030301ffffffffff1a0306071e0f0000780078"),  # line 20
    ],
    # logs/oclean_ble.log:18-18 (OCLEANY3M, poll 2026-03-21 23:18:21)
    "y3m_empty": [
        bytes.fromhex("03072a422300001a031513233a4c009600961003"),  # line 18
    ],
}
