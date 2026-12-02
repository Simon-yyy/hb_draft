"""Real-PDF regressions for image coordinate frames and recovery status."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw

from corelib.image_extractor import crop_image_box, extract_and_bind_figures_and_formulas
from corelib.pdf_render import render_pdf_to_versions
from corelib.source_render import render_source_faithful_md


class ImageCoordinateFrameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "inset.pdf"
        self.box = [0.15, 0.15, 0.35, 0.35]
        self.env = patch.dict("os.environ", {"OCR_INSET_CROP": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)

        image = Image.new("RGB", (200, 200), "white")
        ImageDraw.Draw(image).rectangle([0, 0, 99, 99], fill="red")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        with fitz.open() as document:
            page = document.new_page(width=600, height=800)
            page.insert_image(fitz.Rect(200, 300, 400, 500), stream=stream.getvalue())
            document.save(self.pdf)

        self.output = self.root / "output"
        pages, profiles = render_pdf_to_versions(str(self.pdf), str(self.output), dpi=144)
        self.source = Path(pages[0][1])
        self.assertTrue(profiles[0]["is_inset_scan"])

    def assertRedRegion(self, path):
        with Image.open(path) as image:
            self.assertEqual(image.convert("RGB").getextrema(), ((255, 255), (0, 0), (0, 0)))

    def test_missing_inset_source_does_not_claim_whole_page_crop(self):
        baseline, real = crop_image_box(
            str(self.source), self.box, str(self.root / "baseline.png"), str(self.pdf), dpi=144
        )
        self.assertTrue(real)
        self.assertRedRegion(baseline)
        self.source.unlink()
        (self.source.parent / "raw_manifest.json").unlink()

        with self.subTest(path="direct crop"):
            _, real = crop_image_box(
                str(self.source), self.box, str(self.root / "missing.png"), str(self.pdf), dpi=144
            )
            self.assertFalse(real, "A lost image frame cannot be interpreted as the full PDF page")

        for kind in ("figure", "formula"):
            with self.subTest(path=kind):
                block = {"type": kind, "page": 1, "bbox": self.box,
                         "source_image": "pages/raw/page_0001.png"}
                blocks, figures, formulas = extract_and_bind_figures_and_formulas(
                    [block], [], str(self.pdf), str(self.output)
                )
                self.assertEqual(blocks[0].get("status"), "missing_source_image")
                self.assertTrue(blocks[0].get("image_crop_failed"))
                data = {"requested_pages": [1], "pages": [{"page": 1, "blocks": blocks}],
                        "figures": figures, "formulas": formulas}
                _, mapping = render_source_faithful_md(data, doc_dir=str(self.output))
                self.assertEqual(mapping["fidelity_mode"], "partial_unverified")
                self.assertIn(blocks[0]["image_path"], mapping["missing_images"])

    def test_unreadable_source_does_not_change_coordinate_frame(self):
        self.source.write_bytes(b"not a PNG")
        _, real = crop_image_box(
            str(self.source), self.box, str(self.root / "unreadable.png"), str(self.pdf)
        )
        self.assertFalse(real)

    def test_source_dpi_recovers_the_same_inset_region(self):
        self.source.unlink()
        blocks, _, _ = extract_and_bind_figures_and_formulas(
            [{"type": "figure", "page": 1, "bbox": self.box,
              "source_image": "pages/raw/page_0001.png", "source_dpi": 144}],
            [], str(self.pdf), str(self.output)
        )
        self.assertTrue(self.source.is_file())
        self.assertFalse(blocks[0].get("image_crop_failed", False))
        self.assertRedRegion(self.output / blocks[0]["image_path"])

    def test_explicit_pdf_frame_preserves_full_page_coordinates(self):
        output, real = crop_image_box(
            None, self.box, str(self.root / "pdf_frame.png"), str(self.pdf), dpi=144
        )
        with fitz.open(self.pdf) as document:
            pixmap = document[0].get_pixmap(
                matrix=fitz.Matrix(2, 2), clip=fitz.Rect(90, 120, 210, 280), alpha=False
            )
            expected = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        self.assertTrue(real)
        with Image.open(output) as actual:
            self.assertEqual(actual.size, expected.size)
            self.assertEqual(actual.convert("RGB").tobytes(), expected.tobytes())


if __name__ == "__main__":
    unittest.main()
