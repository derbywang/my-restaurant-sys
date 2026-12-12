"""The settings step of the on-site install (scripts/onsite_install.sh): what comes after the data pack.

The data pack (`ury-datapack`) writes the menu, tables, accounts and devices. This module does the rest of the checklist:
price mode Tax Inclusive (before the pack), the Traceback of the error page OFF, the invoice registration left OFF (it is switched on by hand with the real number), the two discount
switches OFF, and a `deploy_check` with no FAIL. Each function prints what it did and raises when the site is not as the
checklist wants it, so `bench execute` exits with an error and the script stops. Nothing here knows a shop's name: the
restaurant comes from the Excel file (the shop sheet)."""

import frappe

DISCOUNT_FIELDS = (("custom_enable_discount", "Enable Discount"), ("allow_discount_change", "Allow User to Edit Discount"))


class OnsiteError(frappe.ValidationError):
	pass


def restaurant_in_pack(pack):
	"""Print the restaurant name of the shop sheet of the Excel file (the script passes it on to the later steps)."""
	from ury.setup.datapack.shell import load

	data, _ordering, errors = load(pack)
	# only the shop sheet matters here: the other errors of the file are shown, with their reason, by the plan step
	if not data or not data.get("shop"):
		raise OnsiteError("Excel ファイルの「店舗」シートを読めません: " + "; ".join(errors[:1]))
	print(data["shop"][0].values["restaurant"])


def profiles_of(restaurant):
	return frappe.get_all("POS Profile", filters={"restaurant": restaurant, "disabled": 0}, fields=["name", *[f for f, _ in DISCOUNT_FIELDS]])


def discount_on(restaurant):
	"""[(POS Profile, label of the switch that is on)]"""
	return [(p.name, label) for p in profiles_of(restaurant) for field, label in DISCOUNT_FIELDS if p.get(field)]


def state(restaurant):
	"""Read-only: print what the settings of the restaurant are now (the dry run of the script shows this)."""
	_state(restaurant)


def _state(restaurant):
	row = frappe.db.get_value("URY Restaurant", restaurant, ["price_mode", "invoice_registered"], as_dict=True)
	if not row:
		raise OnsiteError(f"レストラン「{restaurant}」がサイトにありません。先にセットアップウィザードを実行してください。")
	print(f"価格モード: {row.price_mode or 'Tax Exclusive'}")
	print(f"インボイス登録(invoice_registered): {'ON' if row.invoice_registered else 'OFF'}")
	on = discount_on(restaurant)
	print("割引の設定: " + ("; ".join(f"{p}: {label} が ON" for p, label in on) if on else "2 項目とも OFF"))
	return row


def set_price_mode(restaurant):
	"""Price mode -> Tax Inclusive (URY refuses it while unpaid orders exist). It is done BEFORE the data pack: the pack's
	price column means tax-included prices in this mode (and the exclusive-mode rules for the prices do not apply).
	invoice_registered stays as it is: it must be OFF here (it is switched on by hand with the real number). Commits."""
	row = _state(restaurant)
	if row.invoice_registered:
		raise OnsiteError("invoice_registered がすでに ON です。この手順では ON にしません（OFF のまま）。意図した状態か確認してください。")
	if (row.price_mode or "Tax Exclusive") != "Tax Inclusive":
		doc = frappe.get_doc("URY Restaurant", restaurant)
		doc.price_mode = "Tax Inclusive"
		doc.save()  # URY refuses it while unpaid orders exist
		frappe.db.commit()
		frappe.clear_cache()
		print("→ 価格モードを Tax Inclusive にしました")
	print("✓ 価格モード Tax Inclusive / インボイス登録 OFF")


def error_page(apply=0):
	"""System Settings `allow_error_traceback` OFF: with it on, the error page shows the Traceback to whoever meets an error
	(a FAIL of `deploy_check`). A setting of the site only. Without `apply` it only says what would be done. Commits."""
	if not frappe.db.get_single_value("System Settings", "allow_error_traceback"):
		print("✓ allow_error_traceback は OFF です")
		return
	if not int(apply):
		print("→（--apply で）allow_error_traceback を OFF にします")
		return
	frappe.db.set_single_value("System Settings", "allow_error_traceback", 0)
	frappe.db.commit()
	frappe.clear_cache()
	print("→ allow_error_traceback を OFF にしました")


def check_discount(restaurant, turn_off_discount=0):
	"""The two discount switches must be OFF (`turn_off_discount` switches them off first). Run it after the data pack and
	after any wizard run: the wizard switches both on again in a Japanese shop where both are off."""
	if int(turn_off_discount):
		for name, _label in discount_on(restaurant):
			for field, _l in DISCOUNT_FIELDS:
				frappe.db.set_value("POS Profile", name, field, 0)
		frappe.db.commit()
		frappe.clear_cache()
		print("→ 割引の 2 項目を OFF にしました")
	on = discount_on(restaurant)
	if on:
		raise OnsiteError("割引が ON です（セットアップウィザードが ON に戻します）: " + "; ".join(f"{p}: {label}" for p, label in on) + "。--turn-off-discount を付けて再実行するか、Desk の POS Profile で OFF にしてください。")
	print("✓ 割引の 2 項目 OFF")


def finish(restaurant):
	"""The last look, after the settings: the discount switches again (a wizard run in between would have switched them on) and
	`deploy_check` with no FAIL. Warnings are shown, not counted."""
	from ury.ury.api import deploy_check

	_state(restaurant)
	on = discount_on(restaurant)
	if on:
		raise OnsiteError("割引が ON です: " + "; ".join(f"{p}: {label}" for p, label in on))
	results = deploy_check.run()
	fails = [r for r in results if r["level"] == "FAIL"]
	warns = [r for r in results if r["level"] == "WARN"]
	if fails:
		raise OnsiteError(f"deploy_check に FAIL が {len(fails)} 件あります（" + " / ".join(f"{r['check']}" for r in fails) + "）。内容は上の deploy_check の表示を見て、直してからもう一度実行してください。")
	print(f"✓ deploy_check: FAIL 0 件、警告 {len(warns)} 件")
