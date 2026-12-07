"""Remove placeholder lettering from the SMC blank once before deployment."""
from pathlib import Path
import argparse
import cv2
import numpy as np
from PIL import Image


def prepare(source: Path, output: Path) -> None:
    with Image.open(source) as original:
        pixels = np.array(original.convert('RGB'))
    # Mask entire text regions (including shadows) while avoiding panel borders.
    # Coordinates use the original 2172 x 2872 source supplied for SMC.
    boxes = [(780, 2155, 1405, 2275), (745, 2290, 1425, 2478), (610, 2570, 1290, 2698)]
    mask = np.zeros(pixels.shape[:2], dtype=np.uint8)
    sx, sy = pixels.shape[1] / 2172, pixels.shape[0] / 2872
    for x1, y1, x2, y2 in boxes:
        mask[round(y1 * sy):round(y2 * sy), round(x1 * sx):round(x2 * sx)] = 255
    cleaned = cv2.inpaint(pixels, mask, 12, cv2.INPAINT_TELEA)
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cleaned).save(output, optimize=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    prepare(args.source, args.output)
