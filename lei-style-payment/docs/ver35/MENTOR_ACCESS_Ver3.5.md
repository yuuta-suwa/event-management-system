# LEI STYLE Ver.3.5 メンター確認環境（第3工程）

- 対象：Vercelプロジェクト `lei-style-payment-demo`（チーム GMPDCASP）
- 方針：**Vercel Authentication（保護範囲＝全URL `all`）を維持したまま**、確認する人だけに期限付きで見せる。保護を外す・公開範囲を広げる操作はしない。
- 注意：
  - Vercelの画面の表記は更新で変わることがある。迷ったら「Deployment Protection」の公式ドキュメントで確認する。
  - デモのログイン画面には、架空データ用の共通パスワードと検証用アカウントが表示される（D-03）。共有を受けた人は社長権限でも操作できる。共有するのは、架空データであることを理解したメンターに限る。

## 1. 共有方法の選び方

| 方法 | 向いている場面 | 相手に必要なもの | 失効 |
|---|---|---|---|
| A. メールでの個別アクセス許可（推奨） | 特定のメンターに継続して見てもらう | Vercelアカウント（無料可）でのログイン | 許可を取り消すまで |
| B. Shareable Link（期限付きリンク） | 会議中などに一時的に見せる | なし（リンクを開くだけ） | 設定した期限、または取り消し |

Bは「リンクを知っている人なら誰でも開ける」ため、転送されると範囲が広がる。期限を短く（24〜72時間）し、使い終わったら取り消す。

## 2. 事前確認（毎回）

1. Vercelのダッシュボードで `lei-style-payment-demo` → **Settings** → **Deployment Protection** を開く。
2. **Vercel Authentication** が有効で、対象が「All Deployments（本番ドメインを含む）」になっていることを確認する。「Standard Protection」や「本番ドメイン以外」では、本番URLが誰でも開ける状態になる（D-00）。
3. 別のブラウザ（シークレットウィンドウ）で `https://lei-style-payment-demo.vercel.app` を開き、Vercelのログイン画面に転送されることを確認する。

## 3. 方法A：メールで個別にアクセスを許可する（推奨）

1. 本番URL `https://lei-style-payment-demo.vercel.app` を、チームメンバーとしてログインしたブラウザで開く。
2. 画面右下のVercelツールバー、またはダッシュボードのデプロイ画面にある **Share** を押す。
3. 共有ダイアログで、メンターのメールアドレスを入力してアクセスを許可する。
4. メンターには「Vercelにそのメールアドレスでログインしてから、本番URLを開く」と伝える。
5. 取り消し：同じ共有ダイアログ、または **Settings → Deployment Protection** のアクセス管理から、該当のメールを削除する。

メンターがVercelアカウントを作れない場合は、方法Bを使う。

## 4. 方法B：Shareable Link を発行する

### 4.1 ダッシュボードから

1. Vercelダッシュボード → `lei-style-payment-demo` → **Deployments** で、現在の本番デプロイ（Production・Current）を開く。
2. 右上の **Share** を押し、**Shareable Link**（リンクを知っている人がアクセスできる）を作成する。有効期限を選べる場合は、24〜72時間にする。
3. 表示されたURL（末尾に `?_vercel_share=...` が付く）をコピーし、メンターに個別に送る。チャンネルや公開の場所には貼らない。
4. メンターはリンクを開くだけで閲覧できる。開いたブラウザにはCookieが保存され、期限まで有効になる。
5. 取り消し：
   - 同じ **Share** の画面で、リンクを取り消す（Revoke）か作り直す。
   - または **Settings → Deployment Protection** の Shareable Links 一覧から削除する。
6. 再デプロイについて：デプロイごとに作ったリンクは、新しい本番デプロイには引き継がれない。再デプロイ後は、リンクが有効か確認する。

### 4.2 API・CLIから（期限を確実に付けたい場合）

本番ドメイン（またはデプロイ）に対して、有効期限付きのリンクを作る。`ttl` を省略すると**無期限**になるので、必ず指定する。

```bash
curl -X PATCH "https://api.vercel.com/aliases/lei-style-payment-demo.vercel.app/protection-bypass?teamId=<チームID>" \
  -H "Authorization: Bearer $VERCEL_TOKEN" -H "Content-Type: application/json" \
  -d '{"ttl": 259200}'
```

- `ttl` は秒数。259200は72時間。
- 取り消すときは `{"revoke": {"secret": "<リンクの値>", "regenerate": false}}` を送る。
- `VERCEL_TOKEN` はチームメンバー個人のトークンを使い、共有しない。

## 5. 自動テスト用のバイパス（メンター用ではない）

- 本番URLで自動検証（`tests/remote_e2e_v35.py`、`tests/remote_ui_v35.py`）を行うときだけ、**Settings → Deployment Protection → Protection Bypass for Automation** で秘密値を発行する。
- 秘密値はリクエストヘッダー `x-vercel-protection-bypass` で送る。
- 秘密値はリポジトリ・チャット・ドキュメントに残さない。検証が終わったら、同じ画面で失効させる。
- 2026-12-12の検証で使った秘密値は、検証完了後に失効済み。

## 6. 共有記録（運用）

共有するたびに、次の項目を記録する（個人情報は最小限にする）。

| 日付 | 方法 | 相手（役割） | 期限 | 取消日 | 担当 |
|---|---|---|---|---|---|
| | A／B | 例：メンター（報酬規程） | | | |
