import Link from "next/link";
import {Mail,Phone,UserCheck,UserX} from "lucide-react";
import {AppHeader} from "@/components/app-header";
import {requireUser} from "@/server/authz";
import {isLocalDemo} from "@/server/authz";
import {listStaffAccounts} from "@/features/staff/staff-service";
import {StaffCreateForm} from "@/features/staff/staff-create-form";
import {ROLE_LABEL,STATUS_LABEL} from "@/features/staff/staff-domain";
const notices:Record<string,string>={created:"スタッフを登録しました。仮パスワードを、本人にお伝えください。",deleted:"スタッフを削除しました。",archived:"スタッフを削除しました（受付・入金などの記録が残っているため、記録は残し、ログインできない「削除済み」にしました）。",demo:"ローカルデモでは保存せず、操作フローだけ確認できます。"};
export default async function StaffPage({searchParams}:{searchParams:Promise<{notice?:string}>}){
  await requireUser(["SUPER_ADMIN"]);
  const {notice}=await searchParams;
  const all=isLocalDemo()?[]:await listStaffAccounts();
  const live=all.filter(s=>!s.archived),archived=all.filter(s=>s.archived);
  return <><AppHeader active="staff"/><main className="content-shell">
    <div className="page-heading"><div><p className="eyebrow">STAFF</p><h1>スタッフ管理</h1><p>システム管理者・イベント管理者・受付スタッフのアカウントを、登録・修正・停止・削除できます。操作できるのはシステム管理者だけです。</p></div></div>
    {notice&&<div className="success-banner">{notices[notice]??"保存しました。"}</div>}
    <section className="staff-layout">
      <div className="staff-list"><h2>登録スタッフ <span>{live.length}名</span></h2>
        {live.length===0&&<p className="ledger-note">登録されているスタッフはいません。</p>}
        {live.map(s=><article key={s.id} className={s.status!=="ACTIVE"?"staff-row-off":undefined}>
          <div className="avatar">{s.name.slice(0,1)}</div>
          <div><strong>{s.name}</strong><span><Mail/>{s.email}</span>{s.phone&&<span><Phone/>{s.phone}</span>}
            <span className="staff-meta"><b className={`role-chip role-${s.role}`}>{ROLE_LABEL[s.role]}</b>{s.managedEvents>0&&<small>担当イベント {s.managedEvents}件</small>}</span></div>
          <div className="staff-actions"><span className={s.status==="ACTIVE"?"active-chip":"off-chip"}>{s.status==="ACTIVE"?<UserCheck/>:<UserX/>}{STATUS_LABEL[s.status]??s.status}</span>
            <Link className="ledger-edit-link" href={`/staff/edit?id=${s.id}`}>編集・削除</Link></div>
        </article>)}
        {archived.length>0&&<details className="staff-archived"><summary>削除済み（{archived.length}名）</summary><p className="ledger-note">受付・入金などの記録が残っているため、記録は残したまま、ログインできなくしたスタッフです。</p>
          <ul>{archived.map(s=><li key={s.id}>{s.name}（{ROLE_LABEL[s.role]}）</li>)}</ul></details>}
      </div>
      <StaffCreateForm/>
    </section>
  </main></>;
}
