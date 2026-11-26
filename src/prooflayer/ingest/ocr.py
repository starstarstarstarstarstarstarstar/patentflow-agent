"""Reading text from the picture of a page (OCR), behind the `OcrEngine` interface.

The engine here is RapidOCR on ONNX Runtime (CONTRACT decision D3; `tesseract` is not installed
on the build machine). Its models come inside the pip package, so nothing is downloaded when it
runs. It is imported only when the first page needs it: importing this module costs nothing
and works on a machine where the package is missing.

OCR text is a guess. Every block made from it is marked `source = ocr` and carries the
engine's own confidence, so a citation into OCR text can be shown with a warning.
"""

from __future__ import annotations

from importlib import metadata
from typing import Any

from prooflayer.models import BoundingBox, OcrLine


def ocr_unavailable_reason() -> str | None:
    """None when RapidOCR can be used here, else the reason in one line (for a test's skip)."""
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except Exception as error:  # ImportError, or a missing system library under OpenCV
        return f"rapidocr-onnxruntime cannot be imported: {type(error).__name__}: {error}"
    return None


class RapidOcrEngine:
    """`OcrEngine` on `rapidocr-onnxruntime`. Runs on the processor; no GPU, no network."""

    def __init__(self) -> None:
        try:
            version = metadata.version("rapidocr-onnxruntime")
        except metadata.PackageNotFoundError:
            version = "missing"
        self.name = f"rapidocr-onnxruntime/{version}"
        self._engine: Any = None

    def _load(self) -> Any:
        if self._engine is None:
            reason = ocr_unavailable_reason()
            if reason:
                raise RuntimeError(reason)
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()  # loads three small models, about 0.2 s
        return self._engine

    def read(self, image_png: bytes) -> list[OcrLine]:
        result, _seconds = self._load()(image_png)
        lines = []
        # Each entry: four corner points (the box may be slightly tilted), the text, the score.
        # The score arrives as a string in version 1.2 and as a number in later ones.
        for corners, text, score in result or []:
            xs = [float(point[0]) for point in corners]
            ys = [float(point[1]) for point in corners]
            if not str(text).strip():
                continue
            lines.append(
                OcrLine(
                    text=str(text).strip(),
                    # The smallest upright box around the four corners.
                    bbox=BoundingBox(x0=min(xs), y0=min(ys), x1=max(xs), y1=max(ys)),
                    confidence=min(1.0, max(0.0, float(score))),
                )
            )
        # Top to bottom. The parser decides about columns afterwards, with the same rules it
        # uses for text that came from the file.
        return sorted(lines, key=lambda line: (line.bbox.y0, line.bbox.x0))
