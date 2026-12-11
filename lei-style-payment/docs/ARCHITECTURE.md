# 検証版の構造・外部接続計画

```mermaid
flowchart TD
    Staff[スタッフ本人] --> UI[HTML/CSS/JavaScript PWA]
    Admin[社長・管理者] --> UI
    UI --> API[FastAPI / HTTPonly Cookie + CSRF]
    API --> SQLite[(ローカルSQLite / 検証DB)]
    API --> Evidence[非公開写真・PDF]
    API --> PDF[報酬明細PDF・年間CSV ZIP]
    SQLite --> Outbox[外部通知キュー / 未送信]
    SQLite -. 未接続 .-> Sheets[Google Sheets管理台帳]
    UI -. 模擬取込のみ .-> Growth[Growth UP日報]
    Outbox -. 未接続 .-> Email[Eメール/ Web Push]
    Admin -. 外部で実行 .-> Bank[銀行振込 / 経理]
```

## 開発中の状態機械
- `draft -> submitted -> reviewing -> needs_reconciliation -> staff_pending -> owner_pending -> confirmed -> receipt_pending -> complete`
- `returned`, `disputed` は例外状態。
- `staff_approved_revision == owner_approved_revision == cases.revision` でのみ報酬確定。
- 同じ案件/同じ振込参照番号の重複登録を拒否。金額修正は計算版を更新し、過去承認を破棄（監査ログ自体は保持）。
- 経理受理は管理者が独立資料の参照番号と金額を照合して記録する実験仕様。
- 支払期日は承認進捗とは別の業務規程に基づく。デモでは支払期限監視の自動強制は未完。

## 本番用構造の推奨
- PostgreSQLなどトランザクションDBを正本にし、非公開オブジェクトストレージへ証憑・明細PDFを保管。
- Google Sheetsは管理台帳としてoutboxから非同期同期、二重反映・再送・権限漏れを防ぐ。
- Growth UPは本人ID/日付/実際の稼働確定根拠を受信し、手動申請と差分照合する。
- 通知はメール送信プロバイダとWeb Push(VAPID)をサーバー側に追加し、送達失敗・通知許可の欠如を管理者が確認。
- 契約・税務・個人情報保護に対応した原本保持・バックアップ・復元・再発行を追加。
