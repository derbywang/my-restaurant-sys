#!/bin/bash
# The on-site install in one script (docs/deploy/onsite-checklist.md, docs/deploy/site-import.md).
#
#   scripts/onsite_install.sh --site <site> --pack <file.xlsx> [--ordering <file>] [--images <dir>] \
#       [--public-url <url>] [--local-url <url>] [--ask-qr-secret | --qr-secret-file <file> | --new-qr-secret] \
#       [--kitchen-name <厨房名>] [--turn-off-discount] [--yes] [--ignore-time] [--apply]
#
# Without --apply it only READS: the checks, the plan of the data pack and the settings now. Nothing is written.
# With --apply: backup -> price mode Tax Inclusive (invoice_registered stays OFF) -> System Settings allow_error_traceback
# OFF -> the data pack (ury-datapack --apply; it
# asks "この内容で取り込みますか？" unless --yes) -> the two discount switches must be OFF (--turn-off-discount switches
# them off) -> deploy_check with no FAIL. Run it AFTER the setup wizard (the wizard switches the discount on again).
# --kitchen-name fills the empty 厨房 cells of the menu sheet (filled cells are kept). Without it, a pack with empty cells
# stops at the plan (step 2), before the backup and any write.
# Run it from the bench directory or anywhere: it finds the bench itself. The QR secret is typed (--ask-qr-secret) or read
# from an owner-only file; it is never a command-line value. Changing the secret, the profile name or the table names makes
# every printed QR code useless.
# Exit 0 = every step went well. The first failing step stops the script and says which.
set -u
BENCH="$(cd "$(dirname "$0")/../../.." && pwd)"
SITE=""; PACK=""; APPLY=0; YES=0; IGNORE_TIME=0; TURN_OFF=0
DATAPACK_OPTS=()
usage() { sed -n '2,/^set -u/{/^set -u/!p}' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --site) SITE="${2:-}"; shift 2;;
    --pack) PACK="${2:-}"; shift 2;;
    --ordering|--images|--public-url|--local-url|--qr-secret-file|--kitchen-name) DATAPACK_OPTS+=("$1" "${2:-}"); shift 2;;
    --ask-qr-secret|--new-qr-secret) DATAPACK_OPTS+=("$1"); shift;;
    --turn-off-discount) TURN_OFF=1; shift;;
    --yes) YES=1; shift;;
    --ignore-time) IGNORE_TIME=1; shift;;
    --apply) APPLY=1; shift;;
    -h|--help) usage;;
    *) echo "知らない引数: $1"; usage;;
  esac
done
[ -n "$SITE" ] && [ -n "$PACK" ] || usage
fail() { echo "✗ $1"; exit "${2:-1}"; }
step() { echo; echo "== $1"; }
# bench execute: show what the step printed; on a failure show the reason, not the Python traceback
run_step() {
  local out rc
  out="$(bench --site "$SITE" execute "$@" 2>&1)"; rc=$?
  if [ $rc -eq 0 ]; then echo "$out"; return 0; fi
  echo "$out" | awk '/^Traceback/ {tb=1; next} tb && /^[A-Za-z_][A-Za-z0-9_.]*(Error|Exception): / { if (!shown) { sub(/^[^:]*: /, "理由: "); print; shown=1 }; next } tb {next} /^During handling/ {next} {print}' | head -n 40
  return $rc
}
cd "$BENCH" || fail "bench ディレクトリに入れません" 2

step "0. 事前の確認"
[ -d "sites/$SITE" ] || fail "サイト $SITE がありません" 2
case "$SITE" in ury.localhost|ury-test.localhost) fail "$SITE は開発・テスト用のサイトです。ここでは実行しません" 2;; esac
[ -f "$PACK" ] || fail "Excel ファイルがありません: $PACK" 2
NOW="$(TZ=Asia/Tokyo date +%H%M)"; echo "日本時間 $(TZ=Asia/Tokyo date '+%H:%M')"
if [ "$IGNORE_TIME" -ne 1 ] && [ "$NOW" -ge 0315 ] && [ "$NOW" -le 0345 ]; then
  fail "深夜のバックアップの時間帯（03:15〜03:45）です。時間をずらしてください（どうしても今なら --ignore-time）" 2
fi
RESTAURANT="$(bench --site "$SITE" execute ury.setup.onsite.restaurant_in_pack --kwargs "{\"pack\": \"$PACK\"}" 2>/dev/null | tail -n 1)"
[ -n "$RESTAURANT" ] || fail "Excel の「店舗」シートからレストラン名を読めません" 2
echo "レストラン: $RESTAURANT"
KW="{\"restaurant\": \"$RESTAURANT\"}"

step "1. いまの設定（読むだけ）"
run_step ury.setup.onsite.state --kwargs "$KW" || fail "レストラン「$RESTAURANT」を読めません。先にセットアップウィザードを実行してください" 3

step "2. データパックの計画（読むだけ。何も書きません）"
if bench --site "$SITE" execute ury.setup.onsite.state --kwargs "$KW" 2>/dev/null | grep -q "価格モード: Tax Exclusive"; then
  echo "※ このサイトの価格モードはまだ税抜です。下の計画は税抜として表示されます（価格の倍数のチェックも税抜用）。--apply では先に税込にしてから取り込みます。"
fi
bench --site "$SITE" ury-datapack "$PACK" "${DATAPACK_OPTS[@]}" || fail "データパックの計画にエラーがあります。上の ✗ を直してください" 4

if [ "$APPLY" -ne 1 ]; then
  run_step ury.setup.onsite.error_page --kwargs '{"apply": 0}' || fail "システム設定を読めません" 3
  echo; echo "（確認だけです。書き込むには --apply を付けてください。）"; exit 0
fi

step "3. バックアップ"
bench --site "$SITE" backup || fail "バックアップに失敗しました。何も書いていません" 5

step "4. 価格モードを税込（Tax Inclusive）にする（データパックの前。価格列が税込の意味になる）"
run_step ury.setup.onsite.set_price_mode --kwargs "$KW" || fail "価格モードの設定に失敗しました。何も取り込んでいません" 7

step "4b. エラー画面に詳細（Traceback）を出さない設定にする（allow_error_traceback を OFF）"
run_step ury.setup.onsite.error_page --kwargs '{"apply": 1}' || fail "allow_error_traceback の設定に失敗しました。何も取り込んでいません" 7

step "5. データパックを取り込む"
LOG="$(mktemp)"
APPLY_OPTS=(--apply); [ "$YES" -eq 1 ] && APPLY_OPTS+=(--yes)
bench --site "$SITE" ury-datapack "$PACK" "${DATAPACK_OPTS[@]}" "${APPLY_OPTS[@]}" 2>&1 | tee "$LOG"
if ! grep -q "取り込みました" "$LOG"; then rm -f "$LOG"; fail "取り込みが終わっていません（取り消した、または失敗しました）。上の表示を見てください" 6; fi
rm -f "$LOG"

step "6. 割引の 2 項目が OFF であること"
run_step ury.setup.onsite.check_discount --kwargs "{\"restaurant\": \"$RESTAURANT\", \"turn_off_discount\": $TURN_OFF}" || fail "割引の確認に失敗しました。データパックは取り込み済みです" 8

step "7. 最後の確認（割引を再検査、deploy_check）"
run_step ury.setup.onsite.finish --kwargs "$KW" || fail "最後の確認に失敗しました" 9
echo; echo "✓ 完了。次：二次元コードの印刷（scripts/qr_pdf.py）、docs/deploy/onsite-checklist.md の続き"
