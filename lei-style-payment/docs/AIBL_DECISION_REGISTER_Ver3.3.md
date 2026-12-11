# AIBL response evaluation / LEI STYLE payment system Ver3.3

Reviewed: 2026-12-08 | Source: uploaded AIBL response workbook | Boundaries: synthetic demo only

## Source integrity

- Total questions: 42; answered: 10 (2 feasible, 8 conditional); unanswered: 32.
- Question identifiers and respondent language are copied below verbatim from the uploaded workbook.
- All implementation decisions and alternative proposals are the assistant engineering assessment, NOT AIBL approvals.
- The work was not run inside Claude Code and has not been deployed into real company systems.

## Decision register

| Source | Decision | Demo coverage | Go-live constraint |
|---|---|---|---|
| Q01 | Conditional feasibility for 20-100 | Local staff/admin/owner end-to-end | 20 x 2 business x 3 month PoC, production acceptance |
| Q02 | Use PostgreSQL-class transactional DB, strong access controls | SQLite-only local demo | Migrate to Postgres + audited policies + private storage |
| Q03 | Keep four read-only reporting views, not 23 mirrored sheets | Four admin-only CSV exports | Implement true Sheets service sync with retry + reconciliation |
| Q05 | Version pay rates by person, business and effective date | Versioned rates and two-person approval | Signed company contract rule, impact simulation and business-default priority |
| Q06 | Accountant must set tax, withholdings and rounding | Unapproved policies block owner; seeded demo-only policy | Written accountant decisions and an approved tax implementation |
| Q08 | Independent reconciliation needs another originating dataset | Numbers-like CSV import and seven-column diff | Accountant-owned export process, common ID, source authenticity |
| Q15 | Both approve exact same statement revision/hash | Enforced in prototype | Real concurrency, atomic transactions, identity/MFA controls |
| Q19 | Contract payment due independent of approval | Due date and alerts independent of approvals | Signed contract rule and unresolved-approval payment exception policy |
| Q27 | JST month-end 7 day alert window with dedupe | JST schedule logic, role-based notifications and outbox | Real scheduler, email delivery, PWA push on physical devices |
| Q36 | Zero operational cost not guaranteed | Demo local can run without service charges | 12 month storage/backups/mail/cost and production availability plan |

## AIBL answered questions - selected source excerpts

These are quotations from the uploaded Excel, not assistant inventions.

### Q01: 全体成立性 / 条件付き
**Source question:** Ver.3.1の一連の業務フロー（本人申請→事業別計算→独立照合→本人/社長承認→振込記録→本人入金確認→履歴出力）は、20→50→100名で実用可能ですか。
**AIBL recommendation:**

・資料の範囲では、20〜100名・月1回の申請は一般的なWebアプリ（PWA）で扱える規模で、方向は妥当と考えます。
・いちばんの障害は技術より「未決のルール」です。税・源泉・端数、成果の認定条件、支払期日、社長の代理承認が決まらないと、計算と承認を確定できません（Q06・Q19）。
・次の障害は「独立照合」です。アプリと同じマスタで計算した値どうしを比べても照合にはならず、Numbersの出力など別の出どころが要ります（Q08）。
・進め方のおすすめ（一度に全部を作らない）：
 1) 経理・税理士にルールを文書で決めていただく
 2) 架空データでPoC（下記の合格条件）
 3) 合格したら、本番の構成と費用をご判断
 4) MVPを開発：本人申請→報酬計算→独立照合→同じ版の明細に本人・社長が承認→振込記録→本人の入金確認→月次一覧
 5) 次に月末リマインド・PDF明細・12か月履歴、最後に原本PDFの一括取込・過去年度の移行
・保証できないもの：iPhoneのプッシュ通知が必ず届くこと（Q27）、銀行の入金そのものの確認（銀行APIを使わない限り本人の申告になります）。

**AIBL risk:**

・ルールが決まる前に作り込むと、作り直しが大きくなります。未決の項目は「確定できない」で止まる作りにします。
・報酬は個人情報なので、本人は自分の分だけ見られることを各層で確かめるテストが必須です。
・本番の報酬データで試作しない方針は、そのまま守ってください。

### Q02: アーキテクチャ / 条件付き
**Source question:** 業務DBを正本、Google Sheetsを同期台帳、PDF/証憑を非公開ストレージとする構造は最適ですか。
**AIBL recommendation:**

・「業務DBが正本、Google Sheetsは同期の台帳、PDF・証憑は非公開ストレージ」という考え方は妥当です。
・比較の結果、A案（PostgreSQL系）を第一候補とします。具体例は Supabase（PostgreSQL＋ログイン＋ストレージ＋行単位の権限）＋ Next.js の画面です。
 選ぶ理由：①承認・確定・振込の記録を「全部成功か全部取り消し」で扱える（トランザクション） ②本人は自分の行だけ、という権限をDB側で強制できる ③ログインと非公開ストレージが一体で、作る量が少ない。
・画面の置き場所：Vercel の無料（Hobby）は利用規約で個人・非商用の利用に限られます。業務で使うなら Vercel Pro（有料）か、Cloudflare Pages / Workers が候補です。
・C案（Cloudflare）は費用を抑えやすい一方、ログイン・権限を自前で作る量が増えます。B案（Sheets＋GAS）は正本にはおすすめしません（方式比較シート）。
・最終的な構成は、PoCで実際に動かしてから決めてください。

**AIBL risk:**

・Supabase の無料は、7日ほど使われないとプロジェクトが止まり、自動バックアップもありません。本番の報酬データを置くなら、自前のバックアップか有料枠が要ります。DBバックアップには証憑ファイル本体が含まれないので、証憑は別にバックアップします（Q36）。
・報酬・氏名は個人情報です。どのサービスに置くか（保存先の国、委託先としての扱い、削除の方法）は、貴社の規程に照らして法務でご確認ください。
・Sheets への同期は失敗する前提で作ります（再送・重複防止・日次の差分チェック）。

### Q03: アーキテクチャ / 条件付き
**Source question:** Google Sheetsの23タブ・242列の同期は必要十分ですか。管理者向け集計ビューを少数シートへ簡素化できますか。
**AIBL recommendation:**

・DBの中は23テーブル程度に分けてよいと考えますが、Google Sheets に23タブ・242列すべてを同期する必要はないと考えます。
・Sheets に出すのは、会社の方が日々見るものに絞る案です。
 1) 月次一覧（スタッフ×月：申請・計算額・本人承認・社長承認・振込予定日・振込実績・入金確認・止まっている理由）
 2) 振込予定と実績（支払日ごとの一覧）
 3) 未完了・差異の一覧
 4) 必要ならマスタの写し（事業・報酬ルールの現在版）
・稼働日の明細・計算の内訳行・通知ログ・監査ログはDBと管理画面で見て、Sheets には出しません。
・Sheets は「見るだけ」にし（今の仕様どおり、Sheetsで直してもDBへは戻さない）、編集できる人も最小限にします。

**AIBL risk:**

・タブと列が多いほど、同期の失敗点と Sheets API の回数（書き込みは1分あたりプロジェクト300回・ユーザー60回）を使います。
・管理画面と同じ情報を Sheets にも置くと、漏れ口が増えます。

### Q05: 報酬計算 / 実現可能
**Source question:** 事業×個人×適用期間の報酬マスタ（日当/固定/歩合/成果単価）を版管理し、月途中変更や複数事業の計算に対応できますか。
**AIBL recommendation:**

・報酬ルールを「事業 × 人 × 適用期間 × 種類（日当・固定・成果・特別単価）」の行で持ちます。
・主な項目：事業ID／スタッフID（空欄なら事業の標準）／種類／単価・率／適用開始日・終了日／優先度／版番号／承認者・承認日時。
・優先順位の案：個人の特別単価 → 個人単価 → 事業の標準単価（最終的な順位は貴社でお決めください）。同じ人・同じ事業・同じ種類で期間が重なる登録は、DBの制約で受け付けないようにできます。
・月の途中の単価変更：稼働日ごとに、その日に有効なルールを当てて合計します。
・複数事業：月次ケース（スタッフ×月）の中に事業ごとの明細を持ち、合計します。
・確定した月は、使ったルールの版を記録し、あとでマスタを変えても書き換わりません。
・テスト：優先順位・月途中の変更・複数事業・期間の重なりの拒否を自動テストにします（受入試験 T11〜T14）。

**AIBL risk:**

・ルールの登録ミスは全員の計算に広がるので、マスタの変更は「登録→別の人が承認」にし、変更前後の差額を一覧で見てから有効にする案をおすすめします（Q09）。

### Q06: 報酬計算 / 条件付き
**Source question:** 税区分・源泉・消費税・非課税交通費・調整額・端数処理の違いを、会社の正式ルールに合わせ安全に自動計算できますか。
**AIBL recommendation:**

・ルールが文書で決まれば、自動計算は技術的に可能です。金額は整数円で扱い、端数を「どの段階で・どちらに丸めるか」もルールとして持たせます。
・経理・税理士の方に決めていただく項目：
 1) 報酬は税込か税抜か、消費税の扱い（スタッフのインボイス登録の有無で変えるか）
 2) 源泉徴収の対象になる報酬があるか、その計算方法
 3) 交通費を報酬に含めるか、実費精算として分けるか
 4) 端数の処理（明細の行ごとか合計か、切り捨て・四捨五入・切り上げ）
 5) 調整額・前月の差額精算の扱い
・入力方法：決まった内容を、経理の方が管理画面でスタッフ（または契約）ごとの「税区分」として登録し、別の人が承認して有効にします。明細には、どのルールで計算したかを表示します。
・未登録・未決のとき：そのスタッフは「確定できない」で止め、経理に知らせます（受入試験 T16）。ルールが変わったら新しい版として登録し、計算し直した明細は再承認に戻します。過去の確定分は書き換えません。

**AIBL risk:**

・税の判断を開発者やAIが決めることは避けてください。誤ると、全員分の支払いと申告に影響します。

### Q08: 独立照合 / 条件付き
**Source question:** 自動報酬計算とNumbers経理原本・独立した実績データを照合し、「同じ式で再計算しただけ」にならない仕組みは可能ですか。
**AIBL recommendation:**

・可能ですが、条件は「比べる相手が別の出どころであること」です。アプリと同じマスタで計算し直した値と比べても照合にはなりません（仕様の「金額が一致しても精度保証と呼ばない」のとおりです）。
・比べる相手の候補：①Numbersで計算した結果のCSV ②会社が認定した成果の件数 ③会社が承認した経費の一覧。
・照合の単位：スタッフ（社員番号などの共通キー）×対象月×事業ごとに、合計額と主な内訳（稼働日数・成果件数・交通費）を比べます。
・判定の案：差が0円なら「一致」／差があれば差額と内訳を表示して経理の確認へ／比べる相手が無ければ「未照合」。
・Numbersから受け取る形の案：毎月、決まった列（社員番号・対象月・事業・稼働日数・成果件数・交通費・合計額）のCSVを書き出してアップロードする形。Numbersを自動で動かす方法は、Macを常に動かす必要があり、おすすめしにくいと考えます（Q10）。

**AIBL risk:**

・Numbers側に共通のキー（社員番号など）がないと、名前での突き合わせになり、取り違えの原因になります。
・Numbersの計算式そのものが正しいかは、アプリでは保証できません。

### Q15: 双方承認 / 実現可能
**Source question:** 本人と社長が完全に同じ明細版・金額・計算ハッシュに対して承認した場合にのみ確定できますか。
**AIBL recommendation:**

・明細を「版」で管理し、版ごとに内訳と金額から作った値（計算ハッシュ）を記録します。承認は「どの版・どのハッシュ・いくら」に押したかを一緒に保存します。
・確定の条件：同じ版・同じハッシュ・同じ金額に、本人と社長の承認がそろったときだけ確定。順番は本人→社長とし、それ以外は受け付けません。
・計算し直した場合は新しい版を作り、前の承認は無効にして、両方の承認を取り直します。古い画面のまま承認した場合はエラーで止めます（受入試験 T28）。
・同時に押された場合の二重確定は、DBのトランザクションと「版番号が一致するときだけ更新する」仕組みで防ぎます。
・承認・差戻し・確定は追記だけで記録し（上書き・削除しない）、誰が・いつ・どの版に・何をしたかを監査画面で見られるようにします。
・通知は確定と同じ処理の中で「送る予定」として記録し、送信は別の処理で行います（送信に失敗しても確定はずれません）。

**AIBL risk:**

・社長が不在のときの代理承認を認めるか、認めるなら誰が・いつまでかは、事前に貴社でお決めください。
・管理者がスタッフを兼ねる場合は、自分の分を自分で承認できないようにします。

### Q19: 支払期日 / 条件付き
**Source question:** 本人/社長承認が遅れた場合も契約上の支払期限を延長せず、経理へ支払期日警告・例外処理できますか。
**AIBL recommendation:**

・支払期日は承認の状態とは別に、契約の条件（締め日・支払日・休日の前倒しか後ろ倒しか）から決めます。承認が遅れても期日は変わりません。
・期日が近いのに承認がそろっていない案件は、期日の数日前（例：5日前・3日前・前日）に経理と社長へ知らせ、管理画面の一番上に出します。
・期日を過ぎた案件は「期日超過」として残し、消しません。
・技術的にはここまで作れます。ただし「承認がそろわないまま期日が来たら、いくら払うか」は貴社のルールです。たとえば次のどれにするかを決めていただく必要があります。
 1) 会社が計算した額で期日に支払い、あとで差額を精算する
 2) 決められた代理承認者が承認して確定させる
 3) 本人と合意できた部分だけを支払う
・振込予定日の変更は理由を必須にし、履歴と本人への通知を残します。

**AIBL risk:**

・契約ごとに支払条件が違う場合は、その条件をマスタとして登録する必要があります。
・支払期日の法的な扱い（契約書や関係する法律）は、貴社でご確認ください。

### Q27: 月末通知 / 条件付き
**Source question:** 月末3日前〜翌月3日（年末・閏年対応）に、本人/担当者/社長の「今対処できる未完了」にだけ日次通知できますか。
**AIBL recommendation:**

・毎日1回、決まった時刻（例：日本時間9:00）に動く定期処理で、その日が通知期間（月末3日前〜翌月3日）かを判定し、終わっていない工程がある人にだけ送ります。
・期間の判定：月末日はその月の暦から計算します（12月なら12/28〜1/3、2月・うるう年も自動）。判定はすべて日本時間で行います。
・送る相手：工程ごとに決めます（未提出・差戻し・本人承認待ち＝本人／審査待ち＝担当者／社長承認待ち＝社長に1日1回まとめて）。
・止める条件：送る直前に状態を確かめ直し、終わっていれば送りません。
・重複防止：「案件・工程・相手・日付・経路」で1件しか記録できない制約を付け、同じ日に同じ通知が2回出ないようにします。
・翌月4日以降：日次の通知はやめ、「期日超過」として管理者の一覧に残し、管理者へまとめて知らせます（頻度は貴社でお決めください）。
・振込前の「入金を確認してください」は送りません（振込実績の登録後に開始）。

**AIBL risk:**

・定期処理の置き場所：Vercel の無料（Hobby）の定期処理は1日1回までで、時刻が最大59分ずれます。時刻を守りたい場合は、ほかの定期処理の仕組み（Cloudflare の Cron など）を試作で確かめてください。
・メールの無料枠は1日の上限が小さいです（Resend の無料は1日100通）。100名に毎日メールを出すと上限に当たるので、Push・アプリ内通知を主にし、メールはまとめて送るなどの工夫が要ります。
・iPhone のプッシュ通知は、iOS 16.4 以降で、ホーム画面に追加したアプリからしか受け取れません。届くことは保証できないので、メールと管理画面の未対応一覧で補います。

### Q36: 無料運用 / 条件付き
**Source question:** 開発・運用の追加費用0円を目標に、20/50/100名で12ヶ月運用できる構成と費用超過条件を試算できますか。
**AIBL recommendation:**

・短期の試行は、無料枠を候補にできます。本番で12か月運用する費用は、実際の証憑のサイズと保存期間を測ってご判断ください。
・証憑の容量の試算：仮に1人あたり月10枚・1枚1MBとし、12か月保存すると、証憑だけで20名は約2.4GB、50名は約6GB、100名は約12GBです（PDF明細やバックアップは別）。
・月末のピーク：100名が数日に集中しても、申請・承認の回数は無料枠の上限（例：Cloudflare Workers の無料は1日10万リクエスト）に比べて小さい見込みです。PoCで実測してください。
・本番を無料枠のまま続けるには、次の3点が課題です。
 1) 証憑の容量：上の試算では、20名でも Supabase 無料のストレージ（1GB）を超えます。写真を縮小して保存する、証憑だけ Cloudflare R2（10GBまで無料）に置く、などの工夫が要ります。
 2) バックアップ：Supabase 無料には自動バックアップがありません。また、SupabaseのDBバックアップには証憑ファイル本体が含まれないため、証憑は別にバックアップし、復元を試しておく必要があります。
 3) メール：Resend 無料は月3,000通・1日100通です。Push・アプリ内通知を主にし、メールはまとめて送ります。
・画面の置き場所：Vercel の無料は個人・非商用の利用に限られるので、業務なら Cloudflare Pages / Workers か Vercel Pro です。
・おすすめ：「追加費用0円」は架空データの試行までとし、本番に入る前に、有料枠を含めた費用を比べてご判断いただく形です。あわせて、サービスが止まったときに手作業の支払いへ戻せる手順を用意してください。

**AIBL risk:**

・Supabase 無料は7日ほど使われないと止まり、再開はダッシュボードから手で行います。
・Vercel は上限を超えるとチームごと止められることがあり、原則30日待ちです。
・Cloudflare Workers の無料は1回の処理のCPU時間が10msで、PDFの生成など重い処理には向きません。
・各社の無料枠・料金は変わることがあります。

## 32 unanswered source questions (NOT approved)

| ID | Priority | Domain | Open question |
|---|---|---|---|
| Q04 | P0 | 既存資産/移行 | 旧PAYMENT PORTAL・月末申請アプリ・Numbers・既存Google Sheetsの機能やデータをどこまで再利用できますか。 |
| Q07 | P0 | 成果確定 | スタッフの自己申告した成果と、会社が承認した成果件数・契約成立情報を、誤計上せず照合できますか。 |
| Q09 | P0 | 計算安全性 | 誤ったマスタ登録や古い単価が多数スタッフに波及する事故をどう防ぎますか。 |
| Q10 | P1 | Numbers連携 | Numbersを経理帳票として残す場合、アプリ→Numbersへの入力転送とPDF自動生成はどこまで可能で、Mac常時稼働が必要ですか。 |
| Q11 | P1 | 申請データ | 同一スタッフの同月・複数事業申請、稼働日重複、再申請、通信断による二重送信を防げますか。 |
| Q12 | P1 | 申請UX | スマホで稼働日数・成果・交通費を迷わず申請でき、1分以内を目標にできるUIは可能ですか。 |
| Q13 | P1 | 交通費/証憑 | 領収書のJPEG/PNG/HEIC/PDFをiPhone/Androidから登録し、安全にプレビュー・保存・再取得できますか。 |
| Q14 | P1 | 交通費/証憑 | 交通費の二重請求・証憑不足・業務外支出や例外をどこまで自動検知でき、どこから人の確認が必要ですか。 |
| Q16 | P0 | 差戻し/再承認 | 承認後の成果・単価・交通費の修正時、旧版・旧承認を残して新計算版を作り、本人と社長の再承認に戻せますか。 |
| Q17 | P1 | 社長承認 | 100名規模で社長による一括承認を可能にしつつ、異常案件だけを個別確認するUXを構築できますか。 |
| Q18 | P1 | 権限/代理 | 社長・経理・管理者・スタッフのRBAC、期限付き代理、兼任者の自己承認禁止は実現可能ですか。 |
| Q20 | P0 | 振込/入金 | 予定額・会社の振込実績額・本人の確認入金額を分離し、追加振込/振込失敗/取消/返金を正確に管理できますか。 |
| Q21 | P1 | 振込/入金 | 銀行APIなしで実際に振り込まれたことを、証跡登録と本人入金報告によってどの程度確認できますか。 |
| Q22 | P1 | 振込日運用 | 振込予定日の一括/個別設定、発行後変更、本人通知、履歴保存、休日調整は実現できますか。 |
| Q23 | P0 | PDF発行 | 報酬内訳をアプリで確認し正式PDFを発行、原本Numbers PDF取込も可能にできますか。 |
| Q24 | P1 | PDF・再発行 | 複数PDF一括取込（暫定100件）・異常PDF検知・重複防止・旧版保持・再ダウンロードに対応できますか。 |
| Q25 | P1 | 履歴・出力 | マイページで直近12ヶ月＋過去年度を閲覧し、月次PDF、年次PDF/CSV/ZIPを本人別に出力できますか。 |
| Q26 | P1 | 履歴・保管 | 申請・計算・双方承認・PDF再発行・入金・差異対応の全履歴を後から追跡し、訂正履歴を消さず保管できますか。 |
| Q28 | P0 | プッシュ通知 | iPhoneのホーム画面PWA、AndroidのWeb Pushは実機で通知受信・通知タップ遷移まで成立しますか。 |
| Q29 | P1 | メール通知 | 20/50/100名の申請・承認催促をEメールで無料範囲に収め、迷惑メール・送信失敗も追跡できますか。 |
| Q30 | P1 | 通知運用 | アプリ通知を既読にしても未完了は残し、未処理者への再通知・管理者エスカレーションを自動化できますか。 |
| Q31 | P0 | 情報保護 | スタッフは本人の報酬・添付・PDFのみ、社長/管理者は権限内のみ閲覧できる設計を保証できますか。 |
| Q32 | P0 | 状態整合性 | 二重クリック・通信断・同時承認・シート同期失敗でも、報酬額と承認状態が矛盾せず復旧できますか。 |
| Q33 | P0 | 保全・復旧 | DB・PDF・監査ログのバックアップとリストアは追加費用0円で何処まで実行・検証できますか。 |
| Q34 | P1 | Sheets同期 | Sheets同期が失敗/制限超過した際、DB正本の記録を失わず差分復旧・二重反映防止ができますか。 |
| Q35 | P1 | 個人情報・保存 | 報酬明細・交通費証憑・操作履歴の保存年限、退職時アクセス停止、誤配布の事故対応は設計に含められますか。 |
| Q37 | P0 | 試作/検証 | 正式着手前に架空データで、申請→自動計算→独立照合→双方承認→振込記録→入金確認を貫通するPoCを実施できますか。 |
| Q38 | P1 | テスト | 64項目のVer3.1受入テストと原本24項目を比較し、漏れのない受入計画にできますか。 |
| Q39 | P1 | 開発体制/引継ぎ | Claude Codeで作成するコードをGitHub/CLAUDE.md/テスト/操作マニュアル付きで、別開発者へ完全引継ぎできますか。 |
| Q40 | P1 | 運用・保守 | 本番稼働後の通知失敗、DB障害、マスタ誤設定、支払期限迫る未承認への運用マニュアルと監視を構築できますか。 |
| Q41 | P2 | より良い方法 | 当初の仕様を尊重しつつ、機能や画面を減らして月次の作業工数・誤計算リスクを下げる代替案はありますか。 |
| Q42 | P2 | 将来拡張 | 今は銀行自動振込とAI解析を入れずに開発し、必要なときだけ追加できる設計にできますか。 |

## Red-team concerns
- A CSV uploaded by an administrator is not guaranteed to have been produced by a separate accountant-controlled system. Require source ownership, file signing/checksum, reconciliation batch approval and anomaly sampling.
- A row matching all seven fields is not proof that the accountant-calculated figures are correct; independent rule validation and signed business inputs still matter.
- Two-person rate approval is an important safeguard, but production also needs rate precedence, effective-window exclusion constraints and pre/post impact review.
- A case approved before the contractual due date can still be paid late. Track due alerts in parallel and establish a legal/finance exception SOP.
- 40 unit/API tests cannot demonstrate production authorization, proof of transfer, physical push delivery, cross-device reliability or tax compliance.

## Summary of completed code changes
- `server/external_csv.py`: seven-column strict CSV parser, field comparison, input validation.
- `server/aibl33_routes.py`: independent check import/results, signed history version listing, reviewed rate changes, due dates and four CSV management views.
- `server/main.py`: no manual evidence substitute, amount/revision bound matching, policy hold, separated reminders and contract due alerts.
- `server/db.py`: additional demo audit, statement snapshot, reconciliations, rate proposals and due date history.
- `web/main.js`: manager UI for CSV upload, due dates, rate proposals and CSV outputs.
- `tests/test_mvp.py`: 40 passing automated tests (synthetic).

## Release assessment
**Prototype testing: continue. Live payroll/contract usage: NO GO.**
Run a staged technical PoC with synthetic 20 persons / 2 businesses / 3 months, independently sourced CSV and 1-yen mismatch, wrong identity and 2-person approvals, then formally approve rules/security/cost before migrating the production data.
