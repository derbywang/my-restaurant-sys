# 税込価格モード（Tax Inclusive）と店舗別設定：設計メモ

状態：2026-12-09 実装中（ブランチ `feature/tax-inclusive-mode`）。実データ（店名・メニュー・価格）は書かない。

## 1. 切替方式
- **`URY Restaurant.price_mode`**（`Tax Exclusive`＝既定、`Tax Inclusive`）。コードは 1 本で、店ごとの違いはこの設定だけ。店名・店舗 ID による分岐は無い。
- 置き場所の理由：URY の「店」の単位は `URY Restaurant` で、伝票（`restaurant`）、税カテゴリ、メニューがすでにここにぶら下がる。複数の店が別々のモードで動ける。POS Profile だと同じ店の複数レジで食い違う。税テンプレートに持たせると税率行（10/8/1%）の仕組みと混ざる。
- 税テンプレートはそのまま共有。税込の伝票では計算時にその伝票の税行の `included_in_print_rate` を 1 にする。保存された伝票の税行が印を持つので、後で設定を変えても既存の伝票は元のモードで読める（`is_inclusive(doc)`）。
- 設定のない店・設定が空の店は**現在と完全に同じ（税抜）**。

## 2. 税込モードの計算（`ury/overrides/pos_invoice.py`）
- 合計＝価格の合計。税率ごとに「税込の対象額 × 率 ÷ (100 + 率)」を店の丸め方（既定は切り捨て）で**1 回だけ**切って内消費税とする。税抜対象額＝残り。
- 各行の `net_amount` は、残りを最大剰余法で配分（合計がぴったり合う）。課税されない行（税率 0 の品目）は税込額＝税抜額。
- 割引（％）は税込価格にかける。合算（会計合算）は税込の対象額を足して 1 回切る。返品は元伝票と同じ規則（全額は元の税、一部は絶対値で 1 回）。
- 税込モードでは「税抜小計 + 消費税 = 合計」が常に成り立つ（ERPNext 標準は行ごとに丸めて 1〜2 円ずれた）。

## 3. 変更ファイル
`pos_invoice.py`（計算）、`order_totals.py`（`prices_incl_tax`、`totals_of`）、`self_ordering.py`（単価・行金額）、`receipt.py` ＋ `ury_jp_receipt.html`（小計・内消費税・課税対象外）、`ury_restaurant.json`（設定）、`ury/setup/datapack/*`（データ記入表、項目 4）、テスト。

## 4. サービス料の拡張点（今回は自動計算しない）
12/20 は「¥1 の品目 × 数量」で足りる。後から自動計算を足すための置き場所だけ決めた（`URY Restaurant`）：
`service_charge_enabled`（有効）、`service_charge_rate`（料率 %）、`service_charge_rounding`（`Round Down` / `Round Half Up`）、`service_charge_taxable`（課税／非課税）。今はどのコードも読まない。計算を足すときは `pos_invoice.py` の合計の前で料率 × 小計の 1 行を追加する。

## 5. 今後の拡張点（実装しない）
- 持ち帰り 8%：`takeaway_tax_category` は既にある。税込モードでは店内・持ち帰りの**税込価格が同じ**か別かの設定（例 `takeaway_price_mode`）を足す。影響は `price_items_for_invoice` と `prices_incl_tax`。
- 混合税率：同一伝票の税率ごとの対象額は計算済み（`gross_by_rate`）。レシートの税率別表示は実装済みで、行の端数配分だけ要確認。
- 店内／持ち帰りの切替：伝票の `order_type`→税カテゴリ→Item Tax Template の既存経路を使う。価格が共通なら追加設定は不要。
- 複数店舗で設定が異なる：`price_mode` は店ごと。伝票の `restaurant` から読むので、そのまま異なる設定で動く。店ごとの切替時は未結伝票がないことを確認する運用（設定変更は営業外に）。

## 6. リスク
- 売上伝票への統合（閉店時）は ERPNext 標準の計算で、税抜＋税と合計が 1〜数円ずれることがある（差額は Write Off 科目で相殺され、仕訳は貸借一致）。
- 設定を営業中に切り替えると、未払いの伝票が元のモードのまま残る。切替は未結伝票ゼロのときだけ。
- 実機（小票 80/58 mm、セルフオーダー）の画面は、ブラウザ・実機での確認が必要。

## 7. 税理士回答（第 2 回）にもとづく追加
- **インボイス未登録の店**：`URY Restaurant.invoice_registered`（既定は未登録）。未登録だと小票に登録番号も「登録番号 未設定」も出さず、題名は「領収書」「ご請求明細」のまま（適格請求書・適格簡易請求書の文言は使わない）。税率別の対象金額、内消費税、税込合計は表示する。登録済みの店は登録番号を印字する。
- **登録項目**：`receipt_trade_name`（屋号）、`receipt_business_name`（事業者名）、`receipt_registration_number`（空なら Company の番号）、`receipt_address`、`receipt_phone`（空なら Company の値）と、印字する項目の選択（`receipt_show_trade_name` / `_business_name` / `_address` / `_phone`）。
- **返品**：税込モードで、全額は元の税、一部は税込金額から 1 回切り捨て、**URY の規則で 1 つの売上に返品は 1 回だけなので、累積返品（部分返品を重ねて全額にする）は起きない（2 回目は拒否される）**。返品伝票は `return_against` で元伝票に結び、返金額（支払い行）・税額・日付を保存する。
- **割引**：12/20 は無効運用にできる（POS Profile の「Enable Discount」と「Allow User to Edit Discount」を両方オフ。サーバーは両方オフだと割引を拒否する）。有効にする場合、税込モードの割引（％）は税込の対象額にかけて**切り捨て**、そこから内消費税を 1 回切って整合させる。
- **紙の緊急運用**：内消費税は「税込対象金額 × 10 ÷ 110、切り捨て」で、システムの計算と同じ（5,000 → 454、3,300 → 300、8,800 → 800。緊急運用文書に例を追記）。
- **税率・価格モードは設定から**：税率は税テンプレートと Item Tax Template の数値、価格モードは `URY Restaurant.price_mode`。コードに税率や価格の値は書かない。将来の税率変更は設定（と `valid_from` 付きの Item Tax Template）の変更だけで対応する。

## 8. 画面・保護・点検（2026-12-10）
- 画面：税込モードでは POS の支払い画面・注文パネルとセルフオーダーのカートが「内消費税 10%」と出し、税抜の対象額は出さない（`totals_of` / `preview_customer_cart` の `inclusive`）。割引があるときの「割引前」行は「（税込）」表記。
- 切替ガード：`URY Restaurant.validate` が、未払いの伝票（POS Invoice の docstatus 0）が 1 件でもある間の `price_mode` の変更を拒否する。
- データ導入：税込モードのサイトでは、取り込み計画に「このサイトは税込モードです。価格列を税込価格として取り込みます」と先頭 5 件（品名と価格）を出す。
- `deploy_check`：割引がオン、価格モードと税テンプレートの食い違い、`invoice_registered` と登録番号の食い違いを警告する。
- `bench migrate` が必要（URY Restaurant の項目）。

## 9. 返品伝票の小票（最小版）
- 返品（`is_return`）の小票は、題を「返品伝票」にする（「領収書」「ご請求明細」ではない）。登録の有無にかかわらず、「適格」「請求書」の文言は使わない。
- 印字：返品日、元の伝票番号、明細（マイナスは返品した数量・金額）、返金額（税込）、（内）消費税等、返金方法。返金額と消費税はプラスの数字で、「お金が戻る」ことは題で示す。
- 今回やらないこと（開業後）：税率別の返還額、返還事業者の名称・登録番号の専用欄（ヘッダーの登録番号は今までどおり出る）。
- 実装：`receipt.py`（`is_return`、`refund_total`、`refund_tax`、`refund_methods`）と `ury_jp_receipt.html`。テスト：`test_receipt`（3 件）、`test_printing_core.TestAReturnSlipOnThePaper`（80mm・58mm）。
