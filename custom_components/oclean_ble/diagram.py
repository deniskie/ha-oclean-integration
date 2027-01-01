"""SVG renderers for the brush coverage image (pure Python, no HA imports).

Two styles, both driven by the per-zone levels from ``DATA_LAST_BRUSH_ZONE_LEVELS``
(the same rule as the coverage sensor, so image and sensor never disagree):

* ``arch`` – a tooth arch. 14 teeth per jaw; each tooth has an outer half
  (``*_out`` zone) and an inner half (``*_in`` zone).
* ``ring`` – a ring of 8 segments. Top half = upper jaw, bottom half = lower
  jaw, outer ring = outer surfaces, inner ring = inner surfaces. The arc length
  shows the normalised seconds per zone up to the 30 s target.

Both use the mirror view: the user's left side is drawn on the left, upper jaw
on top, exactly as in the official app (``dental_cast8_left_up_*`` assets).

The SVG has a transparent background and switches colours with
``prefers-color-scheme`` so it reads well on light and dark dashboards.
"""

from __future__ import annotations

import math

from .const import (
    AREA_COVERAGE_NORM_THRESHOLD,
    DIAGRAM_STYLE_RING,
    TOOTH_AREA_NAMES,
    ZONE_LEVEL_COVERED,
    ZONE_LEVEL_NONE,
    ZONE_LEVEL_SHORT,
)

_W, _H = 360, 368
_CX = _W / 2

#: Per-zone target in seconds for the ring: 240 s programme / 8 zones.
RING_TARGET_S = 30

_STYLE = (
    "<style>"
    ".z0{fill:#d3d8de}.z1{fill:#e8970a}.z2{fill:#0f9a76}"
    ".in.z0{fill:#e4e8ec}.in.z1{fill:#f4c063}.in.z2{fill:#62c6a6}"
    ".s0{stroke:#d7dbe0}.s1{stroke:#e69a0c}.s2{stroke:#109b78}"
    ".gum{stroke:#f6ecec}.seam{stroke:#ffffff}"
    ".gap{stroke:#ffffff}.grid{stroke:#c9ced4}.ink{fill:#14110f}.mute{fill:#5b6068}.tick{stroke:#14110f}"
    "@media (prefers-color-scheme: dark){"
    ".z0{fill:#3b414b}.z1{fill:#f2b33d}.z2{fill:#2fc79d}"
    ".in.z0{fill:#2d323a}.in.z1{fill:#b4842c}.in.z2{fill:#1f8a6d}"
    ".s0{stroke:#3a3f49}.s1{stroke:#f2b33d}.s2{stroke:#2fc79d}"
    ".gum{stroke:#2a252b}.seam{stroke:#1c1c1c}"
    ".gap{stroke:#1c1c1c}.grid{stroke:#4a4f59}.ink{fill:#eceef3}.mute{fill:#a3a9b3}.tick{stroke:#eceef3}"
    "}"
    "text{font-family:Inter,Roboto,Arial,sans-serif}"
    "</style>"
)

_VALID_LEVELS = (ZONE_LEVEL_NONE, ZONE_LEVEL_SHORT, ZONE_LEVEL_COVERED)


def _level(levels: dict[str, int] | None, zone: str) -> int:
    value = (levels or {}).get(zone, ZONE_LEVEL_NONE)
    return value if value in _VALID_LEVELS else ZONE_LEVEL_NONE


def _wrap(body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {_H}" width="{_W}" height="{_H}">'
        + _STYLE
        + "".join(body)
        + "</svg>"
    )


# ---------------------------------------------------------------------------
# Style "arch"
# ---------------------------------------------------------------------------

_ARCH_TEETH = 14
_ARCH_RX, _ARCH_RY = 112, 122
_ARCH_SPREAD = 1.42  # radians from the front teeth to the back of the last molar
_ARCH_JAWS = (("upper", 150, -1), ("lower", 218, 1))  # (jaw, centre y, direction)
_ARCH_GAP = 2.0  # space between neighbouring teeth along the arch

# Relative crown size per tooth from the front: central incisor, lateral incisor,
# canine, two premolars, two molars. (width along the arch, depth across it)
_TOOTH_SHAPES = ((1.00, 0.80), (0.86, 0.80), (0.92, 0.92), (1.00, 0.98), (1.00, 1.00), (1.32, 1.08), (1.24, 1.06))


def _jaw(jaw: str) -> tuple[float, int]:
    return next((c, d) for name, c, d in _ARCH_JAWS if name == jaw)


def _arc_table(steps: int = 400) -> list[tuple[float, float]]:
    """(phi, arc length from the front) samples along one half of the arch."""
    table = [(0.0, 0.0)]
    length = 0.0
    for i in range(1, steps + 1):
        p0 = _ARCH_SPREAD * (i - 1) / steps
        p1 = _ARCH_SPREAD * i / steps
        dx = _ARCH_RX * (math.sin(p1) - math.sin(p0))
        dy = _ARCH_RY * (math.cos(p1) - math.cos(p0))
        length += math.hypot(dx, dy)
        table.append((p1, length))
    return table


_ARC = _arc_table()
_HALF_LEN = _ARC[-1][1]
_SCALE = (_HALF_LEN - _ARCH_GAP * len(_TOOTH_SHAPES)) / sum(w for w, _d in _TOOTH_SHAPES)


def _phi_at(length: float) -> float:
    for (p0, l0), (p1, l1) in zip(_ARC, _ARC[1:], strict=False):
        if l1 >= length:
            return p0 + (p1 - p0) * (length - l0) / (l1 - l0)
    return _ARCH_SPREAD


def _front_index(k: int) -> int:
    """Position from the front (0 = central incisor) of tooth *k* (0 = leftmost)."""
    half = _ARCH_TEETH // 2
    return half - 1 - k if k < half else k - half


def tooth_size(k: int) -> tuple[float, float]:
    """(width, depth) of tooth *k* in SVG units."""
    w, d = _TOOTH_SHAPES[_front_index(k)]
    return w * _SCALE, d * _SCALE * 2.0


def tooth_geometry(jaw: str, k: int) -> tuple[float, float, float, str]:
    """Return (x, y, rotation_deg, side) of tooth *k* (0 = leftmost) in *jaw*.

    Mirror view: k < 7 is the user's left side, drawn on the left. The rotation
    turns the local -y axis away from the arch centre, so local y < 0 is the
    outer (buccal) half and y > 0 the inner (lingual) half.
    """
    cy, direction = _jaw(jaw)
    i = _front_index(k)
    along = _ARCH_GAP / 2 + sum(w for w, _d in _TOOTH_SHAPES[:i]) * _SCALE + _ARCH_GAP * i
    along += _TOOTH_SHAPES[i][0] * _SCALE / 2
    phi = _phi_at(along) * (-1 if k < _ARCH_TEETH // 2 else 1)
    x = _CX + _ARCH_RX * math.sin(phi)
    y = cy + direction * _ARCH_RY * math.cos(phi)
    # Outward normal of the ellipse at this point (away from the arch centre).
    nx = math.sin(phi) / _ARCH_RX
    ny = direction * math.cos(phi) / _ARCH_RY
    # rotate(a) maps the local (0, -1) to (sin a, -cos a); with a = atan2(ny, nx) + 90°
    # that equals the normalised (nx, ny).
    rotation = math.degrees(math.atan2(ny, nx)) + 90
    side = "left" if k < _ARCH_TEETH // 2 else "right"
    return x, y, rotation, side


def _half_tooth(w: float, d: float, *, outer: bool) -> str:
    """One tooth half in local coordinates. Both halves together form one crown
    that tapers towards the inside of the arch (the inner arc is shorter), with a
    rounder outer end; the shared edge at y = 0 is straight."""
    mid = w * 0.44  # half width at the shared edge
    tip = w * 0.5 if outer else w * 0.34  # half width at the free end
    r = min(tip * 0.85, 10.0) if outer else min(tip * 0.8, 6.0)
    sgn = -1 if outer else 1
    end = sgn * d / 2
    bend = end - sgn * r
    sweep = 1 if outer else 0
    return (
        f"M{-mid:.1f} 0L{-tip:.1f} {bend:.1f}A{r:.1f} {r:.1f} 0 0 {sweep} {-tip + r:.1f} {end:.1f}"
        f"H{tip - r:.1f}A{r:.1f} {r:.1f} 0 0 {sweep} {tip:.1f} {bend:.1f}L{mid:.1f} 0Z"
    )


def _gum_path(jaw: str) -> str:
    cy, direction = _jaw(jaw)
    pts = []
    for i in range(41):
        phi = -_ARCH_SPREAD + 2 * _ARCH_SPREAD * i / 40
        pts.append((_CX + _ARCH_RX * math.sin(phi), cy + direction * _ARCH_RY * math.cos(phi)))
    return "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts)


def _quadrant_label(x: float, y: float, seconds: float) -> str:
    # Rounded down, so a quadrant just below the limit never shows the limit itself.
    return f'<text x="{x:.1f}" y="{y:.1f}" font-size="16" text-anchor="middle" class="ink">{int(seconds)} s</text>'


def render_arch(levels: dict[str, int] | None, quadrants: dict[str, float] | None = None) -> str:
    """Render the tooth-arch diagram for the given zone levels.

    *quadrants* (Oclean One): seconds per quadrant, written inside the arch.
    """
    depth = max(tooth_size(k)[1] for k in range(_ARCH_TEETH))
    body = [
        f'<line x1="24" y1="184" x2="{_W - 24}" y2="184" class="grid" stroke-dasharray="3 6"/>',
    ]
    for jaw, _cy, _dir in _ARCH_JAWS:
        body.append(
            f'<path d="{_gum_path(jaw)}" fill="none" class="gum" stroke-width="{depth + 8:.0f}" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
        )
        for k in range(_ARCH_TEETH):
            x, y, rot, side = tooth_geometry(jaw, k)
            w, d = tooth_size(k)
            lv_out = _level(levels, f"{jaw}_{side}_out")
            lv_in = _level(levels, f"{jaw}_{side}_in")
            body.append(
                f'<g transform="translate({x:.1f} {y:.1f}) rotate({rot:.1f})">'
                f'<path data-zone="{jaw}_{side}_out" d="{_half_tooth(w, d, outer=True)}" class="z{lv_out}"/>'
                f'<path data-zone="{jaw}_{side}_in" d="{_half_tooth(w, d, outer=False)}" class="z{lv_in} in"/>'
                f'<line x1="{-w * 0.44 + 2:.1f}" y1="0" x2="{w * 0.44 - 2:.1f}" y2="0" class="seam" '
                'stroke-width="1" opacity=".55"/>'
                "</g>"
            )
    for quadrant, seconds in (quadrants or {}).items():
        x = _CX - 38 if quadrant.endswith("left") else _CX + 38
        body.append(_quadrant_label(x, 130 if quadrant.startswith("upper") else 250, seconds))
    body.append('<text x="24" y="178" font-size="15" class="mute">L</text>')
    body.append(f'<text x="{_W - 24}" y="178" font-size="15" text-anchor="end" class="mute">R</text>')
    return _wrap(body)


# ---------------------------------------------------------------------------
# Style "ring"
# ---------------------------------------------------------------------------

# Quadrant → (start, end) angle in degrees, clockwise from 12 o'clock.
_RING_QUADRANTS = {
    "upper_left": (270, 360),
    "upper_right": (0, 90),
    "lower_right": (90, 180),
    "lower_left": (180, 270),
}
_RING_FACES = {"out": (132, 26), "in": (98, 22)}  # face → (radius, band width)
_RING_CY = 186
_RING_GAP_DEG = 2.5


def _polar(r: float, deg: float) -> tuple[float, float]:
    rad = math.radians(deg)
    return _CX + r * math.sin(rad), _RING_CY - r * math.cos(rad)


def _arc(r: float, a0: float, a1: float) -> str:
    x0, y0 = _polar(r, a0)
    x1, y1 = _polar(r, a1)
    large = 1 if a1 - a0 > 180 else 0
    return f"M{x0:.1f} {y0:.1f}A{r} {r} 0 {large} 1 {x1:.1f} {y1:.1f}"


def zone_seconds(
    areas: dict[str, int] | None, duration_s: int | None, raw_seconds: bool = False
) -> dict[str, float] | None:
    """Zone values in seconds: ``raw / sum * duration`` (app formula).

    *raw_seconds*: the brush already reports seconds (``protocol.coverage_rule``).
    """
    if areas and raw_seconds:
        return {z: float(max(0, int(areas.get(z, 0)))) for z in TOOTH_AREA_NAMES}
    if not areas or not duration_s or duration_s <= 0:
        return None
    total = sum(max(0, int(areas.get(z, 0))) for z in TOOTH_AREA_NAMES)
    if total <= 0:
        return None
    return {z: max(0, int(areas.get(z, 0))) / total * duration_s for z in TOOTH_AREA_NAMES}


def render_ring(
    levels: dict[str, int] | None,
    seconds: dict[str, float] | None = None,
    duration_s: int | None = None,
    quadrants: dict[str, float] | None = None,
    threshold_s: int = AREA_COVERAGE_NORM_THRESHOLD,
) -> str:
    """Render the zone-ring diagram; *threshold_s* places the coverage tick.

    Without *seconds* every brushed zone fills its whole segment (level colour only).
    *quadrants* (Oclean One): one seconds label per quadrant, and the centre counts quadrants.
    """
    body: list[str] = []
    covered = 0
    for quadrant, (a0, a1) in _RING_QUADRANTS.items():
        left = quadrant.endswith("left")
        lower = quadrant.startswith("lower")
        # The fill grows from the front teeth (vertical centre line) towards the molars.
        grows_clockwise = left == lower
        s0, s1 = a0 + _RING_GAP_DEG, a1 - _RING_GAP_DEG
        for face, (r, band) in _RING_FACES.items():
            zone = f"{quadrant}_{face}"
            lv = _level(levels, zone)
            covered += lv == ZONE_LEVEL_COVERED
            body.append(f'<path d="{_arc(r, s0, s1)}" fill="none" class="s0" stroke-width="{band}" opacity=".55"/>')
            if seconds is not None:
                frac = min(seconds.get(zone, 0.0) / RING_TARGET_S, 1.0)
            else:
                frac = 1.0 if lv != ZONE_LEVEL_NONE else 0.0
            span = (s1 - s0) * frac
            if span > 0.5 and lv != ZONE_LEVEL_NONE:
                f0, f1 = (s0, s0 + span) if grows_clockwise else (s1 - span, s1)
                body.append(
                    f'<path data-zone="{zone}" d="{_arc(r, f0, f1)}" fill="none" class="s{lv}" stroke-width="{band}"/>'
                )
            if seconds is not None:
                # Tick at the coverage threshold.
                t = (s1 - s0) * threshold_s / RING_TARGET_S
                tick = s0 + t if grows_clockwise else s1 - t
                x0, y0 = _polar(r + band / 2, tick)
                x1, y1 = _polar(r - band / 2, tick)
                body.append(
                    f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" class="tick" opacity=".35"/>'
                )
                mid = (a0 + a1) / 2
                lr = r + band / 2 + 15 if face == "out" else r - band / 2 - 14
                lx, ly = _polar(lr, mid)
                cls = "ink" if face == "out" else "mute"
                label = f"{round(seconds.get(zone, 0.0))} s" if face == "out" else f"{round(seconds.get(zone, 0.0))}"
                body.append(
                    f'<text x="{lx:.1f}" y="{ly + 5:.1f}" font-size="14" text-anchor="middle" class="{cls}">'
                    f"{label}</text>"
                )
        if quadrants:
            lx, ly = _polar(_RING_FACES["out"][0] + 36, (a0 + a1) / 2)
            body.append(_quadrant_label(lx, ly + 5, quadrants.get(quadrant, 0.0)))
    # Both faces of a One quadrant share its level, so 8 zones count as 4 quadrants.
    count = f"{covered // 2}/4" if quadrants else f"{covered}/8"
    body.append(
        f'<line x1="{_CX - 150}" y1="{_RING_CY}" x2="{_CX + 150}" y2="{_RING_CY}" class="gap" stroke-width="5"/>'
    )
    body.append(
        f'<text x="{_CX}" y="{_RING_CY - 2}" font-size="30" font-weight="600" text-anchor="middle" class="ink">'
        f"{count}</text>"
    )
    if duration_s:
        body.append(
            f'<text x="{_CX}" y="{_RING_CY + 20}" font-size="14" text-anchor="middle" class="mute">'
            f"{duration_s // 60}:{duration_s % 60:02d}</text>"
        )
    body.append('<text x="12" y="30" font-size="16" class="mute">L</text>')
    body.append(f'<text x="{_W - 12}" y="30" font-size="16" text-anchor="end" class="mute">R</text>')
    return _wrap(body)


def render_coverage_svg(
    style: str,
    levels: dict[str, int] | None,
    areas: dict[str, int] | None = None,
    duration_s: int | None = None,
    quadrants: dict[str, float] | None = None,
    threshold_s: int = AREA_COVERAGE_NORM_THRESHOLD,
    raw_seconds: bool = False,
) -> str:
    """Render the coverage diagram in *style* (``arch`` default, ``ring``)."""
    if style == DIAGRAM_STYLE_RING:
        seconds = zone_seconds(areas, duration_s, raw_seconds)
        return render_ring(levels, seconds, duration_s, quadrants, threshold_s)
    return render_arch(levels, quadrants)
