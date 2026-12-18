"""The text of the owner's daily report (plain text; WeCom takes 2048 bytes at most).

The language is a setting (`ury_owner_report_lang`: "ja", the default, or "zh"). Payment method names are printed as
they are registered in the system.
"""

from decimal import ROUND_HALF_UP, Decimal

from frappe.utils import flt, getdate

from ury.ury.owner_report import aggregate

LIMIT_BYTES = 2048
LANGUAGES = ("ja", "zh")
DEFAULT_LANGUAGE = "ja"

TEXTS = {
	"ja": {
		"weekdays": "月火水木金土日",
		"subject": "【日報】{day}",
		"head": "【日報】{day}（{weekday}）{start}〜{end}",
		"sales": "売上（税込・返品控除後）　{amount}",
		"invoices": "伝票　{count} 件　伝票単価 {average}",
		"returns": "返品　{count} 件　{amount}",
		"by_mode": "支払方法別",
		"warning": "⚠ 数字が合いません：支払方法の合計 {paid} ≠ 売上 {sales}（差 {difference}）",
		"no_sales": "売上なし（伝票 0 件）",
		"no_branch": "（分店なし）",
		"unpaid_still": "※ {cutoff} 時点で未会計、現在も未会計：{count} 件 {amount}（草稿・会計待ち）",
		"unpaid_later": "※ {cutoff} 時点で未会計、その後会計済み（次の営業日の売上）：{count} 件 {amount}",
		"open_shifts": "※ 閉じていないシフトが {count} 件あります（上の数字は伝票から数えています）",
		"footer": "※ 参考の集計です。帳簿（会計記録）が正です。",
		"cut": "\n…（長いため省略）",
	},
	"zh": {
		"weekdays": "一二三四五六日",
		"subject": "【日报】{day}",
		"head": "【日报】{day}（周{weekday}）{start}～{end}",
		"sales": "销售额（含税，已扣退款）　{amount}",
		"invoices": "账单　{count} 张　每单均价 {average}",
		"returns": "退款　{count} 张　{amount}",
		"by_mode": "按支付方式",
		"warning": "⚠ 数字对不上：支付方式合计 {paid} ≠ 销售额 {sales}（相差 {difference}）",
		"no_sales": "无销售（账单 0 张）",
		"no_branch": "（无分店）",
		"unpaid_still": "※ {cutoff} 时未结账，目前仍未结账：{count} 张 {amount}（草稿，待结账）",
		"unpaid_later": "※ {cutoff} 时未结账，之后已结账（计入下一营业日）：{count} 张 {amount}",
		"open_shifts": "※ 有 {count} 个收银班次尚未结班（以上数字按账单统计）",
		"footer": "※ 仅供参考，以账簿（会计记录）为准。",
		"cut": "\n…（内容过长，已省略）",
	},
}


def language(value):
	"""A known language, else the default."""
	value = (value or "").strip().lower()
	return value if value in LANGUAGES else DEFAULT_LANGUAGE


def yen(amount):
	amount = int(Decimal(str(flt(amount))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))  # 四捨五入 (not Python's round-half-even)
	return f"-¥{abs(amount):,}" if amount < 0 else f"¥{amount:,}"


def fit(text, limit=LIMIT_BYTES, mark=TEXTS["ja"]["cut"]):
	"""The text cut to `limit` bytes of UTF-8 at a line end (never in the middle of a character)."""
	if len(text.encode("utf-8")) <= limit:
		return text
	room = limit - len(mark.encode("utf-8"))
	kept = []
	used = 0
	for line in text.split("\n"):
		size = len(line.encode("utf-8")) + 1
		if used + size > room:
			break
		kept.append(line)
		used += size
	return "\n".join(kept) + mark


def block(data, label=None, cutoff="05:00", lang=DEFAULT_LANGUAGE):
	t = TEXTS[language(lang)]
	lines = []
	if label:
		lines.append(f"■ {label}")
	lines.append(t["sales"].format(amount=yen(data["sales"])))
	lines.append(t["invoices"].format(count=data["invoices"], average=yen(data["average"])))
	returns = data["returns"]
	lines.append(t["returns"].format(count=returns["count"], amount=yen(returns["total"])))
	if data["by_mode"]:
		lines.append(t["by_mode"])
		lines.extend(f"　{mode}　{yen(amount)}" for mode, amount in data["by_mode"])
	unpaid = data.get("unpaid") or {}
	for key, text in (("still", "unpaid_still"), ("later", "unpaid_later")):
		part = unpaid.get(key) or {}
		if part.get("count"):
			lines.append(t[text].format(cutoff=cutoff, count=part["count"], amount=yen(part["total"])))
	if data.get("open_shifts"):
		lines.append(t["open_shifts"].format(count=data["open_shifts"]))
	return lines


def subject(day, lang=DEFAULT_LANGUAGE):
	"""The subject of the mail: 【日報】2026-12-17 (zh: 【日报】…)."""
	return TEXTS[language(lang)]["subject"].format(day=getdate(day).isoformat())


def build(report, lang=DEFAULT_LANGUAGE):
	"""`report`: the result of aggregate.collect."""
	lang = language(lang)
	t = TEXTS[lang]
	day = getdate(report["day"])
	cutoff = report.get("cutoff", aggregate.DEFAULT_CUTOFF)
	start, end = aggregate.window(day, cutoff)
	span = {"start": start.strftime("%H:%M"), "end": f"{end:%m-%d} {end:%H:%M}"}
	head = t["head"].format(day=day.isoformat(), weekday=t["weekdays"][day.weekday()], **span)
	branches = report["branches"]
	warnings = [
		t["warning"].format(paid=yen(b["paid"]), sales=yen(b["sales"]), difference=yen(b["difference"]))
		+ (f"〔{b['branch']}〕" if b["branch"] and len(branches) > 1 else "")
		for b in branches
		if not b["self_check_ok"]
	]
	lines = [head] + warnings
	if not branches:
		lines += [t["no_sales"]]
	for b in branches:
		label = (b["branch"] or t["no_branch"]) if len(branches) > 1 else None
		lines.extend(block(b, label, cutoff, lang))
	lines.append(t["footer"])
	return fit("\n".join(lines), mark=t["cut"])


def self_check_ok(report):
	return all(b["self_check_ok"] for b in report["branches"])
