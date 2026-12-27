"""Turns a grey picture of a screen into a page that a text recogniser can read: dark letters on white. Runs in the
helper, on bytes alone.

Tesseract picks one background for a page. A screen has many: a dark button on a light window is a black block to it, and
its words are lost. So the areas of one solid colour are looked for (a row of equal pixels, followed down along its left
edge), and in each of them the distance from its own colour is drawn as darkness.
"""
import re

RUN = 24                                   # a solid row this long begins an area; in pixels of the screen
HIGH, WIDE = 12, 24                        # the least size of an area with text in it
AREAS_MAX = 1500
STEP = 8                                   # grey values this near are one colour: a gradient goes on as one area
_ROUGH = bytes(v // STEP * STEP for v in range(256))
_SOLID = re.compile(rb"(.)\1{%d,}" % (RUN - 1), re.S)
GAIN = 1.6
_INKS = {}


def _ink(level):
    """The table that turns a grey value into its distance from `level`, white for none."""
    if level not in _INKS:
        _INKS[level] = bytes(max(0, 255 - int(abs(v - level) * GAIN)) for v in range(256))
    return _INKS[level]


def areas(grey, width, height):
    """Solid areas (left, top, right, bottom, level) with something in them, the largest first."""
    rough = grey.translate(_ROUGH)
    rows = [rough[y * width:(y + 1) * width] for y in range(height)]
    open_, found = [], []                  # areas that still go on: [left, top, right, colour]
    for y in range(height):
        row, going = rows[y], []
        for a in open_:
            colour = row[a[0] + 1]
            if abs(colour - a[3]) <= STEP:
                a[3] = colour
                going.append(a)
            else:
                found.append((a[0], a[1], a[2], y))
        for m in _SOLID.finditer(row):
            left, right, colour = m.start(), m.end(), m[1][0]
            mine = next((a for a in going if a[3] == colour and a[0] - RUN <= left and right <= a[2] + RUN), None)
            if mine:                       # round corners: the first rows are shorter
                if left < mine[0]:
                    mine[0] = left
                mine[2] = max(mine[2], right)
            else:
                going.append([left, y, right, colour])
        open_ = going
    found += [(a[0], a[1], a[2], height) for a in open_]
    out = []
    for left, top, right, bottom in found:
        if right - left < WIDE or bottom - top < HIGH:
            continue
        inside = b"".join(grey[y * width + left:y * width + right] for y in range(top + 2, bottom - 2, 3))
        level = max(set(inside[::7]), key=inside.count)
        if inside.count(level) < len(inside) - 8:          # else there is nothing in it
            out.append((left, top, right, bottom, level))
    out.sort(key=lambda a: (a[0] - a[2]) * (a[3] - a[1]))
    return out[:AREAS_MAX]


def page(grey, width, height, big, big_width, big_height):
    """The page, as large as `big`, which is the same picture enlarged. The edge of an area becomes white too: a frame
    around a word is read as a letter, or keeps the word from being seen."""
    out = bytearray(big)
    across, down = big_width / width, big_height / height
    for left, top, right, bottom, level in areas(grey, width, height):
        x, to = max(0, int((left - 1) * across)), min(big_width, int((right + 1) * across) + 1)
        first, last = int((left + 1) * across) + 1, int((right - 1) * across)
        upper, lower = int((top + 1) * down) + 1, int((bottom - 1) * down)
        ink, blank = _ink(level), b"\xff" * (to - x)
        for y in range(max(0, int((top - 1) * down)), min(big_height, int((bottom + 1) * down) + 1)):
            line = y * big_width
            out[line + x:line + to] = blank
            if upper <= y < lower:
                out[line + first:line + last] = big[line + first:line + last].translate(ink)
    return bytes(out)
