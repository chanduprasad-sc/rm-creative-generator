"""Prepare the supplied blank Year End template once, before deployment.

Removes baked placeholder labels so omitted fields leave no empty labels.
The deployed app uses the prepared PNG and does not run inpainting per job.
"""
from pathlib import Path
import argparse
import cv2
import numpy as np
from PIL import Image


def prepare(source: Path, output: Path) -> None:
    with Image.open(source) as original:
        canvas = original.convert('RGB').resize((2884, 3438), Image.Resampling.LANCZOS)
    pixels = np.array(canvas)
    # Coordinates in the 1000 x 1192 review preview; all are placeholder text only.
    boxes = [(66, 738, 327, 805), (66, 861, 215, 907), (66, 922, 150, 966),
             (66, 981, 150, 1026), (66, 1040, 150, 1087)]
    mask = np.zeros(pixels.shape[:2], dtype=np.uint8)
    factor = canvas.width / 1000
    for index, box in enumerate(boxes):
        x1, y1, x2, y2 = [round(v * factor) for v in box]
        region = pixels[y1:y2, x1:x2]
        letters = np.uint8(np.min(region, axis=2) > 170) * 255
        letters = cv2.dilate(letters, np.ones((15, 15), np.uint8))
        # Include the template's dark offset shadows below the white lettering.
        shadow = np.zeros_like(letters)
        shadow[12:, 7:] = letters[:-12, :-7]
        mask[y1:y2, x1:x2] = 255 if index == 0 else cv2.bitwise_or(letters, shadow)
    restored = cv2.inpaint(pixels, mask, 12, cv2.INPAINT_TELEA)
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(restored).save(output, optimize=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    prepare(args.source, args.output)
