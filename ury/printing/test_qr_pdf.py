"""The QR PDF command (ury/printing/qr_pdf.py): no site, no database. Dummy names only."""

import os
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

from ury.printing import qr_pdf

PROFILE = "main-profile"
SECRET = "s" * 40
URL = "https://order.example.test"
TABLES = [f"T{n:02d}" for n in range(1, 11)]


class Run:
	"""One call of the command in a temporary folder."""

	def __init__(self, test, tables=None, secret=SECRET, extra=(), mode=0o600, ask=None):
		self.folder = tempfile.mkdtemp()
		test.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
		self.output = os.path.join(self.folder, "out.pdf")
		self.secret_file = os.path.join(self.folder, "secret.txt")
		with open(self.secret_file, "w") as handle:
			handle.write(secret + "\n")
		os.chmod(self.secret_file, mode)
		self.lines = []
		names = ",".join(tables if tables is not None else TABLES)
		args = ["--profile", PROFILE, "--tables", names, "--public-url", URL, "--output", self.output, *extra]
		args += ["--ask-qr-secret"] if ask else ["--qr-secret-file", self.secret_file]
		self.code = qr_pdf.run(args, getpass_function=ask, echo=self.lines.append)

	@property
	def text(self):
		return "\n".join(self.lines)

	def pdf(self):
		with open(self.output, "rb") as handle:
			return handle.read()


class TestTokens(unittest.TestCase):
	def test_a_token_opens_its_own_table_with_the_secret_only(self):
		token = qr_pdf.build_token(PROFILE, "T01", SECRET)
		self.assertEqual(qr_pdf.decode_token(token, SECRET), (PROFILE, "T01"))
		with self.assertRaises(qr_pdf.QrPdfError):
			qr_pdf.decode_token(token, SECRET + "x")

	def test_a_changed_table_or_a_made_up_token_is_refused(self):
		import base64

		token = qr_pdf.build_token(PROFILE, "T01", SECRET)
		raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode().replace("T01", "T02")
		with self.assertRaises(qr_pdf.QrPdfError):
			qr_pdf.decode_token(base64.urlsafe_b64encode(raw.encode()).decode().rstrip("="), SECRET)
		with self.assertRaises(qr_pdf.QrPdfError):
			qr_pdf.decode_token("not a token", SECRET)

	def test_the_link_has_the_public_address_and_the_parameter_of_the_ordering_page(self):
		url = qr_pdf.link(URL + "/", qr_pdf.build_token(PROFILE, "T01", SECRET))
		query = urlparse(url).query
		self.assertTrue(url.startswith(URL + "/order/?"))
		self.assertEqual(list(parse_qs(query)), [qr_pdf.token_param()])


class TestTheCommand(unittest.TestCase):
	def test_ten_tables_make_two_pages_six_and_four(self):
		run = Run(self)
		self.assertEqual(run.code, 0, run.text)
		from io import BytesIO

		from pypdf import PdfReader

		reader = PdfReader(BytesIO(run.pdf()))
		self.assertEqual(len(reader.pages), 2)
		self.assertAlmostEqual(float(reader.pages[0].mediabox.width), 595.28, places=1)  # A4
		self.assertEqual(sum(t in reader.pages[0].extract_text() for t in TABLES), 6)
		self.assertEqual(sum(t in reader.pages[1].extract_text() for t in TABLES), 4)

	def test_a_table_name_the_text_reader_splits_is_still_found(self):
		# pypdf reads "R-TA" back as "R- TA" (a space after the hyphen before a capital T): the check must not fail for it
		names = ["R-TA", "R-T", "A-T1", "R-01"]
		run = Run(self, tables=names)
		self.assertEqual(run.code, 0, run.text)
		self.assertTrue(os.path.isfile(run.output))

	def test_the_check_still_notices_a_name_that_is_not_in_the_pdf(self):
		data = qr_pdf.render_pdf(qr_pdf.codes_for(PROFILE, ["R-TA", "R-01"], URL, SECRET), None)
		with self.assertRaises(qr_pdf.QrPdfError) as error:
			qr_pdf.verify_pdf(data, ["R-TA", "R-01", "R-99"])
		self.assertIn("R-99", str(error.exception))

	def test_the_page_count_follows_six_a_page(self):
		for count, pages in ((1, 1), (6, 1), (7, 2), (13, 3)):
			run = Run(self, tables=[f"T{n:02d}" for n in range(count)])
			self.assertEqual(run.code, 0, run.text)
			self.assertIn(f"{pages} ページ", run.text)

	def test_the_secret_is_nowhere_in_the_output_or_in_the_file(self):
		run = Run(self)
		self.assertNotIn(SECRET, run.text)
		self.assertNotIn(SECRET.encode(), run.pdf())
		self.assertEqual(oct(os.stat(run.output).st_mode & 0o777), "0o600")

	def test_the_secret_can_be_typed_and_two_different_entries_are_refused(self):
		answers = iter([SECRET, SECRET])
		self.assertEqual(Run(self, ask=lambda _prompt: next(answers)).code, 0)
		answers = iter([SECRET, SECRET + "x"])
		run = Run(self, ask=lambda _prompt: next(answers))
		self.assertEqual(run.code, 1)
		self.assertIn("2 回の入力が違います", run.text)

	def test_a_secret_file_other_people_can_read_is_refused(self):
		run = Run(self, mode=0o644)
		self.assertEqual(run.code, 1)
		self.assertIn("chmod 600", run.text)
		self.assertFalse(os.path.exists(run.output))

	def test_a_short_secret_and_bad_names_are_refused_before_anything_is_written(self):
		for kwargs in (dict(secret="short"), dict(tables=["T01", "T01"]), dict(tables=["T|1"]), dict(tables=[" "])):
			run = Run(self, **kwargs)
			self.assertEqual(run.code, 1, kwargs)
			self.assertFalse(os.path.exists(run.output), kwargs)

	def test_an_existing_pdf_is_not_overwritten_without_force(self):
		run = Run(self)
		before = run.pdf()
		again = qr_pdf.run(["--profile", PROFILE, "--tables", "T01", "--public-url", URL, "--output", run.output, "--qr-secret-file", run.secret_file], echo=lambda _t: None)
		self.assertEqual(again, 1)
		self.assertEqual(run.pdf(), before)
		forced = qr_pdf.run(["--profile", PROFILE, "--tables", "T01", "--public-url", URL, "--output", run.output, "--qr-secret-file", run.secret_file, "--force"], echo=lambda _t: None)
		self.assertEqual(forced, 0)

	def test_the_help_and_the_result_say_that_changing_a_value_voids_the_printed_codes(self):
		self.assertIn("使えなくなります", qr_pdf.build_parser().format_help())
		self.assertIn("使えなくなります", Run(self).text)

	def test_the_sentence_under_a_code_is_in_japanese_by_default(self):
		from io import BytesIO

		from pypdf import PdfReader

		run = Run(self, tables=["T01"])
		self.assertIn("ご注文ください", PdfReader(BytesIO(run.pdf())).pages[0].extract_text())
