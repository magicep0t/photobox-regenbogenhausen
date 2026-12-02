# Photo filters: how to draw or replace costumes

Every folder here is one filter. The photobox finds the people in the picture
and puts the PNG files of the chosen filter on them, in the live view and in
the photo. To change a costume, replace its PNG files; no code is needed.
To add a filter, add a folder. Then deploy (`deploy/deploy.sh`).

## Contents

1. [Files of a filter](#1-files-of-a-filter)
2. [filter.json](#2-filterjson)
3. [Templates](#3-templates)
4. [Rules for the pictures](#4-rules-for-the-pictures)
5. [Close or full body](#5-close-or-full-body)
6. [Trying it out](#6-trying-it-out)
7. [Drawing with the script](#7-drawing-with-the-script)

## 1. Files of a filter

| File | What |
|---|---|
| `filter.json` | name, position in the strip, list of pictures |
| `icon.png` | square picture for the filter strip, about 240 × 240 |
| other `*.png` | the parts of the costume, names freely chosen (`a-z 0-9 - _`) |

The folder name is the filter's id (`a-z`, `0-9`, `-`).

## 2. filter.json

```json
{
  "name": {"de": "Krampus", "en": "Krampus"},
  "order": 30,
  "sprites": [
    {"file": "tail.png", "anchor": "body", "when": "full"},
    {"file": "arm.png", "anchor": "limb", "when": "full", "joints": ["shoulder_l", "elbow_l"]},
    {"file": "arm.png", "anchor": "limb", "when": "full", "joints": ["shoulder_r", "elbow_r"], "flip": true},
    {"file": "head.png", "anchor": "head", "when": "always"}
  ]
}
```

- **Order of the list = order of painting:** the first picture is at the back
  (wings, tail, sack), the last one in front (usually the head).
- `anchor`: the template the picture is drawn on (next chapter).
- `when`: `close` (only the face is visible), `full` (the body too) or `always`.
- `joints`: for `limb` where it starts and ends, for `hand` the one joint it sits on:
  `shoulder`, `elbow`, `wrist`, `hip`, `knee`, `ankle`, each with `_l` or `_r`
  for left or right **in the picture**. If a joint isn't visible, the part is left out.
- `flip`: mirror the picture, so one drawing serves both sides.

A filter with a mistake is left out; the reason is in `journalctl -u photobox`.

## 3. Templates

Each picture is drawn on a template in which the body has a fixed place. The
templates with a pale person and all points marked are in `art/templates/*.svg`:
open one, draw on a layer above it, hide the template, export as PNG.

| Anchor | Template size | Fixed points | Moves with |
|---|---|---|---|
| `head` | 1200 × 1400 | eyes (530, 600) and (670, 600), mouth (600, 750), face from forehead to chin 400 high (y 440–840) | position, size and tilt of the head |
| `body` | 2000 × 2600 | shoulder joints (760, 500) and (1240, 500), middle of the hips (1000, 1120); knees about y 1650, ankles about y 2180 | shoulders and hips |
| `limb` | 400 × 1000 | from (200, 200) to (200, 800), straight down | the two joints; the length is stretched, the thickness follows the body |
| `hand` | 1000 × 1000 | joint (500, 500) | the joint, always upright (things held in the hand) |

`limb` and `hand` use the same scale as `body`: 100 units are equally big on all three.

## 4. Rules for the pictures

- PNG with a **transparent background**, same proportions as the template. The
  resolution is free; ours are 900 × 1050 (head), 1000 × 1300 (body),
  200 × 500 (limb) and 500 × 500 (hand). Much more only costs memory on the Pi.
- **Keep the face free:** guests want to be recognized. Nothing opaque between
  x 420–780 and y 430–840 except small things such as a slim moustache or a
  tongue. Hats end above y 430, beards grow along the jaw and below the mouth.
- The photobox keeps every face free by itself (an ellipse around (600, 640),
  330 wide and 410 high): only the person's own `head` pictures appear there.
- Nothing is cut out behind people: "behind" parts such as wings are covered
  only by the costume itself, so leave the head area (x 850–1150, y 100–450 on
  `body`) empty there.
- Limbs overlap at the joints: round ends look best. Let sleeves and legs reach
  about 80 units beyond the joint.
- No brands or characters of others; this repository is public (MIT).

## 5. Close or full body

Decided for every person separately (`place.py`, `is_full()`): full costume if
both shoulders are found, the shoulders are in the picture and the face is not
higher than 42 % of the picture. Otherwise only `head` pictures are used.

## 6. Trying it out

On the laptop, with a photo of people instead of a camera (never commit it):

```toml
# config.local.toml
[camera]
driver = "mock"
test_image = "/path/to/people.jpg"
```

Start the backend (see CLAUDE.md, Development), open it in the browser, choose
the filter and take a photo. `pytest` checks the shipped filters as well.

## 7. Drawing with the script

The four current costumes are drawn by `art/draw.py` (comic style, pure SVG):
it writes the sources to `art/svg/<filter>/`, the PNG files and `filter.json`
here. **If you replace PNG files by hand, don't run the script for that filter
again**, it would overwrite them. To hand the work to another tool or model,
give it this file, `art/templates/` and the current PNG files as an example.
