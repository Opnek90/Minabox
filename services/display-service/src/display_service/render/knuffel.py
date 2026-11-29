"""Knuffel, the creature on the idle screen.

Drawn filled rather than outlined: on an OLED the lit area is what carries,
and black eyes cut into it read better at thirty pixels than white strokes on
black. Everything is relative to a 40-unit grid, so the same shape works at 28
px on the idle screen and at 44 px when it is puzzled about a figure.

The moods are the whole trick. Eyes are what make something look alive, and a
blink costs about twenty bytes on the bus - one page of the eye row - which is
nothing next to the 1024 of a whole frame.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

AWAKE = "awake"
BLINK = "blink"
ASLEEP = "asleep"
PUZZLED = "puzzled"
WAVE_UP = "wave_up"
WAVE_DOWN = "wave_down"
HUSHED = "hushed"
SINGING = "singing"
BELTING = "belting"
SHAKE_LEFT = "shake_left"
SHAKE_RIGHT = "shake_right"
DANCE_LEFT = "dance_left"
DANCE_RIGHT = "dance_right"

OUTFIT_PARTY = "party"
OUTFIT_SANTA = "santa"
OUTFIT_BUNNY = "bunny"
OUTFITS = (OUTFIT_PARTY, OUTFIT_SANTA, OUTFIT_BUNNY)

MOODS = (
    AWAKE,
    BLINK,
    ASLEEP,
    PUZZLED,
    WAVE_UP,
    WAVE_DOWN,
    HUSHED,
    SINGING,
    BELTING,
    SHAKE_LEFT,
    SHAKE_RIGHT,
    DANCE_LEFT,
    DANCE_RIGHT,
)
WAVING = (WAVE_UP, WAVE_DOWN)
SHAKING = (SHAKE_LEFT, SHAKE_RIGHT)
DANCING = (DANCE_LEFT, DANCE_RIGHT)

# Everything below is in fortieths of the sprite's size.
_GRID = 40.0

# Waving needs room beside him: an arm tucked inside the body outline is
# swallowed by it, and one drawn past the sprite box is silently clipped by
# PIL. So he is wider while waving, and callers reserve the difference.
WAVE_OVERHANG_UNITS = 10


def wave_overhang(size: int) -> int:
    """Extra pixels to the right that a waving Knuffel needs."""
    return round(WAVE_OVERHANG_UNITS * size / _GRID)


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm for Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l_val = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_val) // 451
    month = (h + l_val - 7 * m + 114) // 31
    day = ((h + l_val - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def outfit_for_date(today: date, birthday: str | None = None) -> str | None:
    """Return a festive outfit ('party', 'santa', 'bunny') for *today*, or None.

    *birthday* accepts 'MM-DD' or 'YYYY-MM-DD' and takes priority over seasonal
    outfits so a December or Easter birthday still gets the party hat.
    """
    if birthday:
        parts = birthday.strip().split("-")
        if len(parts) >= 2:
            try:
                b_month = int(parts[-2])
                b_day = int(parts[-1])
                if (today.month, today.day) == (b_month, b_day):
                    return OUTFIT_PARTY
            except ValueError:
                pass
    if today.month == 12 and 1 <= today.day <= 26:
        return OUTFIT_SANTA
    easter = _easter_sunday(today.year)
    if (easter - timedelta(days=2)) <= today <= (easter + timedelta(days=1)):
        return OUTFIT_BUNNY
    return None


def draw(
    canvas: Any,
    x: int,
    y: int,
    size: int,
    mood: str = AWAKE,
    outfit: str | None = None,
) -> None:
    """Draw Knuffel with the top left of his box at (x, y), *size* px across."""
    unit = size / _GRID

    def point(a: float, b: float) -> tuple[int, int]:
        return round(x + a * unit), round(y + b * unit)

    def box(a: float, b: float, c: float, d: float) -> list[tuple[int, int]]:
        return [point(a, b), point(c, d)]

    def stroke() -> int:
        return max(1, round(2 * unit))

    if mood in WAVING:
        # Arm first, so the body draws over the shoulder end of it.
        # Both phases keep the hand clear of the body and near the head: a
        # hand tilting beside the face reads as waving, one dropped alongside
        # the body reads as an arm that has been swallowed by it.
        high = mood == WAVE_UP
        canvas.line(
            [point(33, 17), point(45, 5) if high else point(47, 15)],
            fill=1,
            width=max(2, round(4 * unit)),
        )
        canvas.ellipse(
            box(41, 1, 49, 9) if high else box(43, 11, 50, 19), fill=1
        )

    ear_shift = -1.5 if mood == SHAKE_LEFT else (1.5 if mood == SHAKE_RIGHT else 0.0)
    left_ear_dy = -1.5 if mood == DANCE_LEFT else (1.5 if mood == DANCE_RIGHT else 0.0)
    right_ear_dy = 1.5 if mood == DANCE_LEFT else (-1.5 if mood == DANCE_RIGHT else 0.0)
    if outfit == OUTFIT_BUNNY:
        # Tall bunny ears reaching from the top of the box into the head.
        canvas.ellipse(box(6 + ear_shift, 0, 14 + ear_shift, 16), fill=1)
        canvas.ellipse(box(26 + ear_shift, 0, 34 + ear_shift, 16), fill=1)
    else:
        canvas.ellipse(
            box(4 + ear_shift, max(0.0, 1.5 + left_ear_dy), 15 + ear_shift, 13 + left_ear_dy),
            fill=1,
        )  # left ear
        canvas.ellipse(
            box(25 + ear_shift, max(0.0, 1.5 + right_ear_dy), 36 + ear_shift, 13 + right_ear_dy),
            fill=1,
        )  # right ear
    canvas.ellipse(box(2, 8, 38, 36), fill=1)   # body
    left_foot_dy = -2.0 if mood == DANCE_LEFT else 0.0
    right_foot_dy = -2.0 if mood == DANCE_RIGHT else 0.0
    canvas.ellipse(box(7, 32 + left_foot_dy, 17, 39 + left_foot_dy), fill=1)   # left foot
    canvas.ellipse(box(23, 32 + right_foot_dy, 33, 39 + right_foot_dy), fill=1)  # right foot

    if outfit == OUTFIT_PARTY:
        # Party cone hat between the ears with a small pom-pom on top.
        canvas.polygon([point(15, 9), point(20, 1), point(25, 9)], fill=1)
        canvas.ellipse(box(18.5, 0, 21.5, 3), fill=1)
    elif outfit == OUTFIT_SANTA:
        # Winter cap drooping slightly to the right with a pom-pom at the tip.
        canvas.polygon([point(13, 9), point(21, 1), point(29, 6), point(27, 9)], fill=1)
        canvas.ellipse(box(28, 4, 32, 8), fill=1)

    face_shift = -4.0 if mood == SHAKE_LEFT else (4.0 if mood == SHAKE_RIGHT else 0.0)
    eyes = (point(12 + face_shift, 19), point(28 + face_shift, 19))
    radius = max(1, round(3 * unit))

    if mood in WAVING:
        for cx, cy in eyes:
            canvas.ellipse(
                [cx - radius, cy - radius, cx + radius, cy + radius], fill=0
            )
        mx, my = point(20, 26)
        canvas.arc(
            [
                mx - round(5 * unit),
                my - round(4 * unit),
                mx + round(5 * unit),
                my + round(3 * unit),
            ],
            start=20,
            end=160,
            fill=0,
            width=stroke(),
        )
        return

    if mood == BLINK:
        for cx, cy in eyes:
            canvas.line([(cx - radius, cy), (cx + radius, cy)], fill=0, width=stroke())
        return

    if mood == ASLEEP:
        for cx, cy in eyes:
            canvas.arc(
                [cx - radius, cy - radius, cx + radius, cy + radius],
                start=0,
                end=180,
                fill=0,
                width=stroke(),
            )
        return

    if mood in (SINGING, BELTING):
        # An open mouth for the sound to come out of. Belting is the loudest
        # setting: the eyes scrunch shut and the mouth opens wider - that is
        # the "as loud as it goes" cue, since there is no full row of blocks
        # left to carry it.
        belting = mood == BELTING
        for cx, cy in eyes:
            if belting:
                canvas.arc(
                    [cx - radius, cy - radius, cx + radius, cy + radius],
                    start=180,
                    end=360,
                    fill=0,
                    width=stroke(),
                )
            else:
                canvas.ellipse(
                    [cx - radius, cy - radius, cx + radius, cy + radius], fill=0
                )
        mx, my = point(20, 27)
        w = round((6 if belting else 4) * unit)
        h = round((8 if belting else 5) * unit)
        canvas.ellipse([mx - w, my - h, mx + w, my + h], fill=0)
        return

    for cx, cy in eyes:
        canvas.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=0)

    if mood == PUZZLED:
        # One raised brow. A mouth as well would be mud at this size.
        bx, by = point(25, 12)
        canvas.line(
            [(bx, by), (bx + round(9 * unit), by - round(3 * unit))],
            fill=0,
            width=stroke(),
        )
        return

    if mood in (HUSHED, SHAKE_LEFT, SHAKE_RIGHT):
        # Lips pressed shut: a short flat bar where the smile's arc would be.
        # When shaking his head (SHAKE_LEFT / SHAKE_RIGHT), the sealed mouth
        # shifts with the eyes so the whole face turns left and right.
        lx, my = point(13 + face_shift, 27)
        rx, _ = point(27 + face_shift, 27)
        canvas.line([(lx, my), (rx, my)], fill=0, width=max(2, round(3 * unit)))
        return

    mx, my = point(20, 26)
    canvas.arc(
        [
            mx - round(5 * unit),
            my - round(4 * unit),
            mx + round(5 * unit),
            my + round(3 * unit),
        ],
        start=20,
        end=160,
        fill=0,
        width=stroke(),
    )


def sleep_marks(canvas: Any, x: int, baseline: int, font_for: Any) -> None:
    """Three rising z's, each larger than the last."""
    for offset_x, offset_y, size in ((0, 0, 8), (7, -8, 11), (17, -18, 14)):
        canvas.text(
            (x + offset_x, baseline + offset_y),
            "z",
            fill=1,
            font=font_for(size),
            anchor="ls",
        )
