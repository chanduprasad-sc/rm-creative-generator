"""Prepare a supplied blank Year End slab once, before deployment.

Removes baked placeholder labels so omitted fields leave no empty labels.
The deployed app uses the prepared PNG and does not run inpainting per job.
"""
from pathlib import Path
import argparse
import cv2
import numpy as np
from PIL import Image


# Placeholder name, team labels and separators in width-normalized coordinates.
# The metric panel, portrait frame and campaign artwork are left untouched.
PLACEHOLDERS = {
    "slab-1": [(42, 692, 310, 761), (44, 788, 178, 815),
               (44, 845, 98, 872), (44, 901, 107, 928), (44, 957, 103, 984)],
    "mid": [(72, 604, 350, 638), (71, 678, 124, 702), (71, 716, 124, 737),
            (263, 676, 329, 707), (262, 711, 403, 742)],
    "highest": [(71, 618, 350, 653), (71, 683, 125, 701), (71, 717, 125, 737),
                (264, 677, 331, 706), (263, 712, 403, 743)],
}


def prepare(source: Path, output: Path, slab: str) -> None:
    with Image.open(source) as original:
        canvas = original.convert('RGB')
    pixels = np.array(canvas)
    factor = canvas.width / 1000
    pad = round(6 * factor)
    for index, box in enumerate(PLACEHOLDERS[slab]):
        x1, y1, x2, y2 = [round(v * factor) for v in box]
        region = pixels[y1-pad:y2+pad, x1-pad:x2+pad].copy()
        mask = np.zeros(region.shape[:2], dtype=np.uint8)
        crop = region[pad:-pad, pad:-pad]
        if slab == "slab-1" and index == 0:
            letters = np.uint8((crop[:, :, 0] > 145) & (crop[:, :, 1] > 115) & (crop[:, :, 2] < 110)) * 255
            # The gold name placeholder has a dark offset shadow.
            offset = round(9 * factor)
            letters[offset:] |= letters[:-offset].copy()
        else:
            letters = np.uint8(np.min(crop, axis=2) > 120) * 255
        mask[pad:-pad, pad:-pad] = letters
        spread = 2 * round(1.7 * factor) + 1
        mask = cv2.dilate(mask, np.ones((spread, spread), dtype=np.uint8))
        pixels[y1-pad:y2+pad, x1-pad:x2+pad] = cv2.inpaint(region, mask, 8, cv2.INPAINT_TELEA)
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels).save(output, optimize=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--slab', required=True, choices=PLACEHOLDERS)
    args = parser.parse_args()
    prepare(args.source, args.output, args.slab)
