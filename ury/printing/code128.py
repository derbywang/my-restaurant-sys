"""CODE128 (code sets B and C) as an image for the receipt printer. No Frappe in here.

The bars are drawn at whole dots of the printer (`MODULE_DOTS` for the thinnest bar) so that nothing is resampled on the
way to the paper."""

import base64
import io

MODULE_DOTS = 2  # the thinnest bar: 0.25 mm at 8 dots per mm
QUIET_MODULES = 10  # white on each side, as the symbology asks
HEIGHT_DOTS = 64  # 8 mm

# the widths of bar, space, bar, space, bar, space of the symbols 0..105, then the stop symbol
_WIDTHS = """
212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222
123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321
232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121
313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224
111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111
111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113
114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112
""".split()

_START_B, _START_C, _TO_C, _STOP = 104, 105, 99, 106


def symbols(text):
	"""The symbol values of `text` with start, check and stop. A run of digits at the end goes in code set C (two digits a
	symbol). ValueError for what the code sets cannot write."""
	if not text or any(not 32 <= ord(c) <= 126 for c in text):
		raise ValueError("CODE128 B takes printable ASCII only")
	digits = len(text) - len(text.rstrip("0123456789"))
	digits -= digits % 2
	head, tail = text[: len(text) - digits], text[len(text) - digits :]
	if digits < 4 and head:
		head, tail = text, ""
	values = [_START_B] + [ord(c) - 32 for c in head] if head else [_START_C]
	if head and tail:
		values.append(_TO_C)
	values += [int(tail[i : i + 2]) for i in range(0, len(tail), 2)]
	check = (values[0] + sum(position * value for position, value in enumerate(values[1:], start=1))) % 103
	return values + [check, _STOP]


def modules(text):
	"""The bars and spaces as a string of 1 (black) and 0, without the quiet zones."""
	out = []
	for value in symbols(text):
		for position, width in enumerate(_WIDTHS[value]):
			out.append(("1" if position % 2 == 0 else "0") * int(width))
	return "".join(out)


def data_uri(text, max_dots):
	"""(PNG data URI, width in dots, height in dots) of the barcode with its quiet zones, or None when it does not fit in
	`max_dots` (a thinner bar would not be read by a scanner, so none is printed)."""
	from PIL import Image

	quiet = "0" * QUIET_MODULES
	bars = quiet + modules(text) + quiet
	width = len(bars) * MODULE_DOTS
	if width > max_dots:
		return None
	row = Image.new("L", (width, 1), 255)
	row.putdata([0 if bars[x // MODULE_DOTS] == "1" else 255 for x in range(width)])
	image = row.resize((width, HEIGHT_DOTS), Image.NEAREST)
	out = io.BytesIO()
	image.save(out, "PNG")
	return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode(), width, HEIGHT_DOTS
