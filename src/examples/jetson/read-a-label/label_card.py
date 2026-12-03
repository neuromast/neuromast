"""Draw the sample card in a temporary file using fixed scripted print."""

import sys
from importlib import import_module
from pathlib import Path


def draw(path: Path) -> None:
    cv2 = import_module("cv2")
    np = import_module("numpy")
    card = np.full((352, 672, 3), 255, dtype=np.uint8)
    for token, baseline in (("NEUROMAST", 136), ("A17", 264)):
        cv2.putText(
            card, token, (71, baseline), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4, cv2.LINE_AA
        )
    if not cv2.imwrite(str(path), card):
        raise OSError("unable to draw the label card")


if __name__ == "__main__":
    draw(Path(sys.argv[1]))
