import Link from "next/link";
import {notFound} from "next/navigation";
import {AppHeader} from "@/components/app-header";
import {requireUser} from "@/server/authz";
import {db} from "@/server/db";
import {canManageRoster} from "@/features/roster/backfill-service";
import {listReceptionCandidates} from "@/features/reception/service";
import {saveReceptionists} from "@/features/reception/actions";
import {MIN_RECEPTIONISTS,RECEPTION_ERROR_MESSAGE} from "@/features/reception/domain";
export default async function ReceptionAssignPage({params,searchParams}:{params:Promise<{id:string}>;searchParams:Promise<{notice?:string;error?:string;count?:string}>}){
  const user=await requireUser(["SUPER_ADMIN","EVENT_MANAGER"]);
  const [{id},q]=await Promise.all([params,searchParams]);
  const event=await db.event.findUnique({where:{id},select:{id:true,name:true,managerId:true}});
  if(!event||!canManageRoster(user,event))notFound();
  const people=await listReceptionCandidates(event.id);
  const assigned=people.filter(p=>p.assigned&&!p.suspended).length;
  return <><AppHeader active="events"/><main className="content-shell narrow">
    <div className="page-heading"><div><p className="eyebrow">RECEPTION TEAM</p><h1>受付係の選定</h1><p>{event.name}</p></div><Link className="secondary-link" href={`/events/${event.id}`}>← イベントに戻る</Link></div>
    {q.notice==="saved"&&<div className="success-banner">{q.count==="0"?"受付係の選定を解除しました。":`受付係を${q.count}名に設定しました。`}</div>}
    {q.error&&<div className="form-banner" role="alert">{RECEPTION_ERROR_MESSAGE[q.error]??"保存できませんでした。"}</div>}
    {assigned<MIN_RECEPTIONISTS&&<div className="form-banner">受付係が{assigned}名です。受付が止まらないよう、{MIN_RECEPTIONISTS}名以上を選んでください。</div>}
    <section className="collection-section"><p className="ledger-note">選ばれた人は、このイベントの<strong>受付（QR・受付コード・参加者検索・退出）と参加者名簿の確認</strong>ができます。受付だけを担当する人の画面には、この2つだけが表示されます（電話番号・メールは表示しません）。</p>
      {people.length<MIN_RECEPTIONISTS?<div className="empty-state"><h2>受付スタッフが足りません</h2><p>先に「スタッフ」画面で、役割が<strong>受付スタッフ</strong>の人を{MIN_RECEPTIONISTS}名以上登録してください。{user.role==="SUPER_ADMIN"?<><br/><Link href="/staff">スタッフを登録する →</Link></>:<><br/>（登録はシステム管理者が行います）</>}</p></div>:
      <form action={saveReceptionists} className="reception-pick"><input type="hidden" name="eventId" value={event.id}/>
        <fieldset><legend>受付係にする人（{MIN_RECEPTIONISTS}名以上）</legend>
          {people.map(p=><label key={p.id}><input type="checkbox" name="userId" value={p.id} defaultChecked={p.assigned&&!p.suspended} disabled={p.suspended}/><span><strong>{p.name}</strong><small>{p.email}{p.suspended?"（停止中）":""}</small></span></label>)}
        </fieldset>
        <button>受付係を保存する</button></form>}
    </section>
  </main></>;
}
