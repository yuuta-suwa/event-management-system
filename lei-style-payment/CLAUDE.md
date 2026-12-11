# LEI STYLE Ver.3.4 開発引継ぎ

## 読む順序

README → docs/DEVELOPMENT_INSTRUCTIONS_Ver3.4.md → docs/UI_DESIGN_GUIDE_Ver3.4.md → docs/LINE_SETUP.md → docs/TEST_REPORT_Ver3.4.md。

Ver.3.4はローカル検証版。実報酬・個人情報・銀行振込・本番公開の承認ではない。DEMO_MODE停止を外して公開せず、正式認証・業務規程・データ保護・復元・外部接続を別工程で完成させる。

## 不変条件

1. 申請→審査・計算→独立経理原本照合→経理受理→本人承認→社長承認→外部振込の記録→本人着金確認を保持。
2. 本人と社長は同じrevisionとcalc_hashへ合意。計算変更で古い承認を再利用しない。
3. 銀行振込は経理が外部実行する。LINEから金額確定・送金・承認を実行しない。
4. 稼働日・日数、成果と適用単価、定期／都度／車の交通費、写真／PDF証憑を扱う。車は距離×円/km＋通行料・駐車料で可変訪問先に対応。
5. LINEは許可された管理関係者だけ。申請者へ管理集計を配信しない。
6. 利用者はstaff/admin。管理側閲覧専用者をmanagement_accessで制御し、旧金融API・個人別PDF/CSV/証憑を中央で拒否。
7. LINE連携には本人ログイン・短命コード・署名Webhook・社長有効化が必要。友だち追加や表示名で権限付与しない。
8. 通知は集計のみ。個人名・個別金額・口座・証憑・秘密情報を含めない。URLへ認証秘密を付けない。
9. API受付、既読、本人承認、振込記録、本人着金を別概念として保持。
10. 未照合を差異なしにしない。未解決差異・旧承認・返金後の古い受取確認を正常完了に集計しない。
11. 日次・例外・全件完了を重複防止し、停止・権限解除・予算上限を優先。
12. 外部送信の初期値dry_run。HTTP操作から実LINE送信しない。実配信は本番移行後の独立worker。
13. 月末3日前〜翌月3日の本人督促判定を保持。今回のLINE定期workerとは別経路。
14. DBが正本、LINEは時刻付きの写し。通知で金銭・承認履歴を置き換えない。
15. 新規ユーザーと閲覧権限の作成は原子的に行う。UI非表示だけで権限制限しない。

## 新規ファイル

- server/management.py：母数・範囲・整合確認。
- server/management_routes.py：管理・LINE設定API、Webhook入口。
- server/line_integration.py：署名・連携・宛先・Flex・Outbox・再試行と停止。
- scripts/line_worker.py：scheduled／once／dispatch-only。
- web/：管理6指標、LINE設定、閲覧者UI、スマホ対応。

## 残課題

正式税務・報酬・交通費規程、対象者免除台帳、本番MFA認証、PostgreSQL/RLS等、Growth UP、CSV真正性、Sheets同期、メール/Push、原本保管・復元、100名同時負荷、差異解消/訂正API、完了通知の手動再発行。

テストの合成CSVは承認・照合の仕組みの試験で、経理原本の独立性の証明ではない。テストのLINE通信はTransportモックを使い、実利用者へ送信しない。

```bash
DEMO_MODE=1 LINE_MODE=dry_run PYTHONPATH=. python3 -m pytest -q
node --check web/main.js
node --check web/sw.js
```

変更の理由、回帰結果、実機未実施領域を記録する。価格と公式API条件は接続前に一次資料で再確認する。旧Ver.3.3のテスト件数を現在の結果と混同しない。
