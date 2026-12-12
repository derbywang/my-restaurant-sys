#!/usr/bin/env python3
"""The QR codes of the tables as a PDF. Run it with the bench's Python:  env/bin/python apps/ury/scripts/qr_pdf.py --help
(the code is ury/printing/qr_pdf.py; it needs no site)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ury.printing.qr_pdf import run  # noqa: E402

if __name__ == "__main__":
	sys.exit(run())
