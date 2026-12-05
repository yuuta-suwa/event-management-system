import Link from "next/link";
import {notFound} from "next/navigation";
import {AppHeader} from "@/components/app-header";
import {requireUser} from "@/server/authz";
import {getStaffAccount,listHandoverCandidates,listStaffHistory} from "@/features/staff/staff-service";
import {changeStaffStatus,removeStaff,updateStaff} from "@/features/staff/account-actions";
import {ROLE_HINT,ROLE_LABEL,STAFF_ERROR_MESSAGE,STAFF_ROLES,STATUS_LABEL} from "@/features/staff/staff-domain";
const jst=(d:Date)=>d.toLocaleString("ja-JP",{timeZone:"Asia/Tokyo",year:"numeric",month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"});
const notices:Record<string,string>={updated:"スタッフの登録内容を更新しました。履歴は下に残っています。",suspended:"利用を停止しました。このスタッフはログインできません（ログイン中の場合も、次の操作から使えなくなります）。",resumed:"利用を再開しました。"};
const errors:Record<string,string>={...STAFF_ERROR_MESSAGE,confirm_required:"削除する場合は、確認のチェックを入れてください。"};
export default async function StaffEditPage({searchParams}:{searchParams:Promise<{id?:string;notice?:string;error?:string;detail?:string}>}){
  const me=await requireUser(["SUPER_ADMIN"]);
  const q=await searchParams;
  if(!q.id)notFound();
  const s=await getStaffAccount(q.id);
  if(!s||s.archived)notFound();
  const [history,candidates]=await Promise.all([listStaffHistory(s.id),listHandoverCandidates(s.id)]);
  const self=me.id===s.id;
  return <><AppHeader active="staff"/><main className="content-shell">
    <div className="page-heading"><div><p className="eyebrow">STAFF EDIT</p><h1>スタッフの編集</h1><p>{s.name}（{ROLE_LABEL[s.role]}）{s.status!=="ACTIVE"&&<> ／ <strong>{STATUS_LABEL[s.status]??s.status}</strong></>}{self&&<> ／ ご自身のアカウント</>}</p></div><Link className="secondary-link" href="/staff">← スタッフ一覧に戻る</Link></div>
    {q.notice&&<div className="success-banner">{notices[q.notice]??"保存しました。"}</div>}
    {q.error&&<div className="form-banner" role="alert">{errors[q.error]??"処理できませんでした。"}{q.error==="invalid"&&q.detail&&<> {q.detail}</>}</div>}

    <form action={updateStaff} className="ledger-edit-form">
      <input type="hidden" name="userId" value={s.id}/>
      <h2 className="wide">登録内容の修正</h2>
      <label>氏名<input name="name" required maxLength={80} defaultValue={s.name}/></label>
      <label>メールアドレス（ログインID）<input name="email" type="email" required defaultValue={s.email}/></label>
      <label>役割<select name="role" defaultValue={s.role} disabled={self}>{STAFF_ROLES.map(r=><option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select>{self&&<input type="hidden" name="role" value={s.role}/>}</label>
      <ul className="role-hints wide">{STAFF_ROLES.map(r=><li key={r}><b>{ROLE_LABEL[r]}</b>：{ROLE_HINT[r]}</li>)}</ul>
      <label>電話番号（任意）<input name="phone" type="tel" maxLength={24} defaultValue={s.phone??""}/></label>
      <label className="wide">パスワードの再設定（変えるときだけ。12文字以上）<input name="password" type="password" minLength={12} maxLength={128} autoComplete="new-password" placeholder="空欄のままなら変更しません"/></label>
      {s.managedEvents>0&&<label className="wide">担当イベントの引き継ぎ先（役割を「受付スタッフ」に変えるときだけ必要。担当イベント {s.managedEvents}件）<select name="handoverTo" defaultValue=""><option value="">（引き継がない）</option>{candidates.map(c=><option key={c.id} value={c.id}>{c.name}（{ROLE_LABEL[c.role]}）</option>)}</select></label>}
      <label className="wide">変更メモ（任意。履歴に残ります）<input name="memo" maxLength={300} placeholder="例: 担当替えのため"/></label>
      {self&&<p className="ledger-note wide">ご自身の役割は変更できません（別のシステム管理者が操作してください）。</p>}
      <div className="ledger-edit-actions"><button>保存</button><Link href="/staff">キャンセル</Link></div>
    </form>

    <section className="collection-section"><h2>利用の停止・再開</h2>
      <p className="ledger-note">停止すると、ログインできなくなります（ログイン中の場合も、次の操作から使えなくなります）。登録内容や過去の記録は残り、いつでも再開できます。</p>
      {self?<p className="ledger-note">ご自身のアカウントは停止できません。</p>:
      <form action={changeStaffStatus} className="inline-form"><input type="hidden" name="userId" value={s.id}/><input type="hidden" name="status" value={s.status==="ACTIVE"?"SUSPENDED":"ACTIVE"}/><input name="memo" maxLength={300} placeholder="メモ（任意）"/><button>{s.status==="ACTIVE"?"利用を停止する":"利用を再開する"}</button></form>}
    </section>

    <section className="collection-section"><h2>スタッフの削除</h2>
      <p className="ledger-note">受付・入金・帳簿の編集などの<strong>記録がないスタッフは、完全に削除</strong>します。<strong>記録が残っているスタッフは</strong>、履歴が壊れないよう、記録と名前は残したまま、ログインできない<strong>「削除済み」</strong>にして一覧から外し、メールアドレスを空けます（元に戻す場合は、あらためて登録してください）。</p>
      {self?<p className="ledger-note">ご自身のアカウントは削除できません。</p>:
      <form action={removeStaff} className="ledger-edit-form">
        <input type="hidden" name="userId" value={s.id}/>
        {s.managedEvents>0&&<label className="wide">担当イベントの引き継ぎ先（必須。担当イベント {s.managedEvents}件）<select name="handoverTo" required defaultValue=""><option value="" disabled>選んでください</option>{candidates.map(c=><option key={c.id} value={c.id}>{c.name}（{ROLE_LABEL[c.role]}）</option>)}</select></label>}
        <label className="wide">メモ（任意）<input name="memo" maxLength={300} placeholder="例: 退職のため"/></label>
        <label className="check-inline"><input type="checkbox" name="confirm" required/>このスタッフを削除します（ログインできなくなります）</label>
        <div className="ledger-edit-actions"><button className="danger-btn">削除する</button></div>
      </form>}
    </section>

    <section className="collection-section"><h2>このスタッフの履歴</h2>
      {history.length===0?<p className="ledger-note">まだ履歴はありません。</p>:<table className="data-table"><thead><tr><th>日時</th><th>操作した人</th><th>内容</th><th>メモ</th></tr></thead><tbody>
        {history.map(h=><tr key={h.id}><td>{jst(h.at)}</td><td>{h.actor??"—"}</td><td>{h.summary.map((x,i)=><div key={i}>{x}</div>)}</td><td>{h.memo||"—"}</td></tr>)}
      </tbody></table>}</section>
  </main></>;
}
