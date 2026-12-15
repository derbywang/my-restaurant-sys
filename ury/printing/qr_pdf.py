"""The QR codes of the tables as a PDF, made without a site (`scripts/qr_pdf.py`).

Print the stickers of the tables from a list of table names, the name of the Self Ordering Profile, the public address and
the QR secret. It uses nothing of a site: the token is the one `ury.ury.api.self_ordering.generate_qr_token` makes (the tests
compare the two), the page is the one of `ury/templates/qr/table_qr_print.html` (A4, six to a page).

THE PRINTED CODES BELONG TO FOUR VALUES: the QR secret, the profile name, the table name and the public address. Change any of
the first three and every code already printed stops working (the guest sees "Invalid ordering link"): print them again. The
secret is typed (--ask-qr-secret) or read from a file only its owner can read (--qr-secret-file); it is never a command-line
value, and nothing here stores it or prints it."""

import argparse
import base64
import csv
import getpass
import hashlib
import hmac
import io
import json
import math
import os
import stat
import sys
from pathlib import Path

import pyqrcode
from jinja2 import Environment, FileSystemLoader

PACKAGE = Path(__file__).resolve().parent.parent  # .../ury (the Python package)
TEMPLATES = PACKAGE / "templates"
TEMPLATE = "qr/table_qr_print.html"
PER_PAGE = 6
MIN_SECRET = 32
SENTENCE = "Scan the QR code to place your order"
TITLE = "Table QR codes"


class QrPdfError(Exception):
	pass


def token_param():
	"""The name of the parameter that carries the token in the link (one file for the server and the ordering page)."""
	with open(PACKAGE / "ury" / "api" / "qr_link.json", encoding="utf-8") as handle:
		return json.load(handle)["param"]


def _sign(payload, secret):
	return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def build_token(profile, table, secret):
	"""The same token as `generate_qr_token(profile, table)`: base64url of `profile|table|HMAC-SHA256`."""
	payload = f"{profile}|{table}"
	return base64.urlsafe_b64encode(f"{payload}|{_sign(payload, secret)}".encode()).decode().rstrip("=")


def decode_token(token, secret):
	"""(profile, table) of a token made with `secret`; raises QrPdfError for any other token."""
	try:
		raw = base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode()).decode()
		profile, table, signature = raw.rsplit("|", 2)
	except Exception:
		raise QrPdfError("トークンを読めません") from None
	if not hmac.compare_digest(_sign(f"{profile}|{table}", secret), signature):
		raise QrPdfError("署名が合いません（秘密鍵が違います）")
	return profile, table


def link(public_url, token):
	return f"{public_url.rstrip('/')}/order/?{token_param()}={token}"


def check_values(profile, tables, public_url, secret):
	if not profile or "|" in profile:
		raise QrPdfError("Profile 名が空か、「|」を含んでいます。")
	if not tables:
		raise QrPdfError("卓名がありません。")
	for table in tables:
		if not table or "|" in table or table != table.strip():
			raise QrPdfError(f"卓名「{table}」は使えません（空、前後の空白、「|」は不可）。")
	if len(set(tables)) != len(tables):
		raise QrPdfError("卓名が重複しています。")
	if not public_url.startswith(("https://", "http://")):
		raise QrPdfError("公開アドレスは https:// で始めてください。")
	if len(secret) < MIN_SECRET or any(c.isspace() for c in secret):
		raise QrPdfError(f"秘密鍵は、空白を含まない{MIN_SECRET}文字以上にしてください（長さ {len(secret)}）。")


def qr_svg(text):
	buffer = io.BytesIO()
	pyqrcode.create(text, error="M").svg(buffer, scale=6, quiet_zone=2, xmldecl=False, svgns=True, omithw=True)
	return buffer.getvalue().decode()


def translate(text, language):
	"""The text in the language of the shop's guests (ury/translations/<language>.csv); English when there is none."""
	path = PACKAGE / "translations" / f"{language}.csv"
	if language != "en" and path.is_file():
		with open(path, encoding="utf-8", newline="") as handle:
			for row in csv.reader(handle):
				if len(row) >= 2 and row[0] == text:
					return row[1]
	return text


def codes_for(profile, tables, public_url, secret):
	return [{"table": t, "url": (u := link(public_url, build_token(profile, t, secret))), "svg": qr_svg(u)} for t in tables]


def render_pdf(codes, language="ja"):
	from weasyprint import HTML

	html = Environment(loader=FileSystemLoader(TEMPLATES)).get_template(TEMPLATE).render(
		codes=codes, sentence=translate(SENTENCE, language), title=translate(TITLE, language)
	)
	return HTML(string=html).write_pdf()


def verify_codes(codes, profile, secret):
	"""Every link of the sheet opens its own table with this secret (and does not with another one)."""
	from urllib.parse import parse_qs, urlparse

	for code in codes:
		token = parse_qs(urlparse(code["url"]).query)[token_param()][0]
		if decode_token(token, secret) != (profile, code["table"]):
			raise QrPdfError(f"卓 {code['table']} のトークンが合いません")
		try:
			decode_token(token, secret + "x")
		except QrPdfError:
			continue
		raise QrPdfError("別の秘密鍵でも通るトークンがあります（署名が効いていません）")


def _without_space(text):
	return "".join(text.split())


def verify_pdf(data, tables):
	"""The PDF has the pages and the table names it should."""
	from pypdf import PdfReader

	reader = PdfReader(io.BytesIO(data))
	pages = len(reader.pages)
	if pages != math.ceil(len(tables) / PER_PAGE):
		raise QrPdfError(f"ページ数が合いません（{pages}）")
	# pypdf puts a space into some letter pairs when it reads the text back ("R-TA" comes out as "R- TA"), although the
	# PDF itself is right; so the names are compared without any white space
	text = _without_space("\n".join(page.extract_text() for page in reader.pages))
	missing = [t for t in tables if _without_space(t) not in text]
	if missing:
		raise QrPdfError("PDF に卓名がない: " + ", ".join(missing))
	return pages


def read_secret_file(path):
	if not os.path.isfile(path):
		raise QrPdfError(f"秘密鍵のファイル「{path}」がありません。")
	if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
		raise QrPdfError(f"秘密鍵のファイル「{path}」は、ほかの人も読める状態です。chmod 600 でオーナーだけが読めるようにしてください。")
	with open(path, encoding="utf-8") as handle:
		return handle.read().strip()


def ask_secret(getpass_function=getpass.getpass):
	first = getpass_function("二次元コードの秘密鍵（表示されません）: ").strip()
	if first != getpass_function("もう一度: ").strip():
		raise QrPdfError("2 回の入力が違います。")
	return first


def parse_tables(text, path):
	names = [t.strip() for t in (text or "").split(",") if t.strip()]
	if path:
		with open(path, encoding="utf-8") as handle:
			names += [line.strip() for line in handle if line.strip() and not line.startswith("#")]
	return names


def build_parser():
	parser = argparse.ArgumentParser(
		prog="qr_pdf.py",
		description="卓の二次元コードを A4 の PDF にする（1 ページ 6 枚）。サイトには触りません。",
		epilog="注意: 秘密鍵・Profile 名・卓名のどれかを変えると、印刷済みの二次元コードは全部使えなくなります（読むと「Invalid ordering link」）。"
		"変えたら全部印刷し直してください。秘密鍵は入力かファイルで渡し、PDF とコマンドの表示には出しません。",
	)
	parser.add_argument("--profile", required=True, help="セルフオーダー設定（Self Ordering Profile）の名前。正式名称。変えると印刷済みの二次元コードが使えなくなる")
	parser.add_argument("--tables", help="卓名をカンマで区切る（例: T01,T02,T03）")
	parser.add_argument("--tables-file", help="卓名のファイル（1 行に 1 つ。# で始まる行は無視）")
	parser.add_argument("--public-url", required=True, help="お客様がつながる公開アドレス（https://…）")
	secret = parser.add_mutually_exclusive_group(required=True)
	secret.add_argument("--ask-qr-secret", action="store_true", help="秘密鍵を画面で入力する（表示されません）")
	secret.add_argument("--qr-secret-file", help="秘密鍵だけを書いたファイル（chmod 600）")
	parser.add_argument("--language", default="ja", help="貼り紙の文言の言語（既定 ja）")
	parser.add_argument("--output", required=True, help="PDF の保存先（既にあるファイルは上書きしない）")
	parser.add_argument("--force", action="store_true", help="既にある PDF を上書きする")
	return parser


def run(argv=None, getpass_function=getpass.getpass, echo=print):
	args = build_parser().parse_args(argv)
	try:
		tables = parse_tables(args.tables, args.tables_file)
		secret = read_secret_file(args.qr_secret_file) if args.qr_secret_file else ask_secret(getpass_function)
		check_values(args.profile, tables, args.public_url, secret)
		if os.path.exists(args.output) and not args.force:
			raise QrPdfError(f"「{args.output}」は既にあります（上書きするなら --force）。")
		codes = codes_for(args.profile, tables, args.public_url, secret)
		verify_codes(codes, args.profile, secret)
		data = render_pdf(codes, args.language)
		pages = verify_pdf(data, tables)
		descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
		with os.fdopen(descriptor, "wb") as handle:
			handle.write(data)
	except (QrPdfError, OSError) as error:
		echo(f"✗ {error}")
		return 1
	echo(f"✓ {len(tables)} 枚（{pages} ページ、1 ページ {PER_PAGE} 枚）を {args.output} に書きました（オーナーだけが読めるファイル）。")
	echo("✓ 確認: 各二次元コードのトークンはこの秘密鍵で開き、別の秘密鍵では開かない。PDF のページ数と卓名も合っている。")
	echo("※ 秘密鍵・Profile 名・卓名を変えると、印刷済みの二次元コードはすべて使えなくなります。")
	echo("※ 貼る前に、スマホで 1 枚ずつ読み取って、正しい卓名の画面が出ることを確かめてください。")
	return 0


if __name__ == "__main__":
	sys.exit(run())
