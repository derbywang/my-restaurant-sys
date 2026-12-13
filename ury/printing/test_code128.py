"""CODE128 for the bill (ury/printing/code128.py). No site needed."""

import base64
import io
import unittest

from PIL import Image

from ury.printing import bitmap, code128


class TestCode128(unittest.TestCase):
	def test_the_symbols_of_a_bill_number(self):
		# start B, I N V - 4, then 9793 as two digit pairs in code set C, check, stop
		values = code128.symbols("INV-49793")
		self.assertEqual(values[0], 104)
		self.assertEqual(values[1:6], [ord(c) - 32 for c in "INV-4"])
		self.assertEqual(values[6:9], [99, 97, 93])
		self.assertEqual(values[-2], (values[0] + sum(i * v for i, v in enumerate(values[1:-2], start=1))) % 103)
		self.assertEqual(values[-1], 106)

	def test_digits_only_start_in_code_set_c(self):
		self.assertEqual(code128.symbols("123456")[:4], [105, 12, 34, 56])

	def test_every_symbol_is_eleven_modules_and_the_stop_thirteen(self):
		self.assertEqual(len(code128._WIDTHS), 107)
		self.assertEqual({sum(map(int, widths)) for widths in code128._WIDTHS[:-1]}, {11})
		self.assertEqual(sum(map(int, code128._WIDTHS[-1])), 13)
		self.assertEqual(len(set(code128._WIDTHS)), 107)

	def test_what_cannot_be_written_is_refused(self):
		for text in ("", "伝票1", "A\tB"):
			with self.assertRaises(ValueError):
				code128.symbols(text)

	def test_a_number_too_long_for_the_paper_gets_no_barcode_instead_of_thinner_bars(self):
		self.assertIsNotNone(code128.data_uri("INV-49793", 384))
		self.assertIsNone(code128.data_uri("ACC-PSINV-2026-00001", 384))

	def test_the_image_is_drawn_at_whole_dots(self):
		uri, width, height = code128.data_uri("INV-49793", 384)
		image = Image.open(io.BytesIO(base64.b64decode(uri.split(",")[1]))).convert("L")
		self.assertEqual(image.size, (width, height))
		row = "".join("1" if image.getpixel((x, 0)) == 0 else "0" for x in range(width))
		bars = code128.modules("INV-49793")
		self.assertEqual(row, "0" * 20 + "".join(bit * 2 for bit in bars) + "0" * 20)

	@unittest.skipUnless(__import__("shutil").which("wkhtmltoimage"), "wkhtmltoimage is not installed")
	def test_the_bars_reach_the_paper_dot_for_dot(self):
		uri, width, height = code128.data_uri("INV-49793", 384)
		css = lambda dots: "%.4fpx" % (dots / bitmap.ZOOM)
		html = (
			'<html><head></head><body><div class="jp-receipt"><div style="text-align:center">'
			f'<img src="{uri}" style="width:{css(width)};height:{css(height)}"></div></div></body></html>'
		)
		bits, width_bytes, rows = bitmap.receipt_raster(html, 58)
		lines = {
			"".join(format(byte, "08b") for byte in bits[y * width_bytes : (y + 1) * width_bytes]) for y in range(rows)
		}
		wanted = "".join(bit * 2 for bit in code128.modules("INV-49793"))
		self.assertTrue(any(wanted in line for line in lines))


if __name__ == "__main__":
	unittest.main()
