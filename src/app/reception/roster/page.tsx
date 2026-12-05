import Link from "next/link";
import {AppHeader} from "@/components/app-header";
import {requireUser} from "@/server/authz";
import {listEvents} from "@/features/events/data";
import {receptionRoster} from "@/features/reception/service";
import {pickDefaultEvent} from "@/features/reception/domain";
const time=(d:Date)=>d.toLocaleTimeString("ja-JP",{timeZone:"Asia/Tokyo",hour:"2-digit",minute:"2-digit"});
const pay:Record<string,string>={PAID:"入金済",PENDING:"入金確認中",UNPAID:"未入金"};
export default async function ReceptionRosterPage({searchParams}:{searchParams:Promise<{event?:string;q?:string}>}){
  const user=await requireUser(["SUPER_ADMIN","EVENT_MANAGER","RECEPTION_STAFF"]);
  const q=await searchParams;
  const events=await listEvents(user);
  const selected=events.find(e=>e.id===q.event)??pickDefaultEvent(events);
  const view=selected?await receptionRoster(user,selected.id,q.q):null;
  return <><AppHeader active="roster"/><main className="content-shell">
    <div className="page-heading"><div><p className="eyebrow">ROSTER</p><h1>参加者名簿（確認）</h1><p>受付で確認するための名簿です。電話番号・メールアドレスは表示しません。</p></div>{selected&&<Link className="primary-link" href={`/checkin?eventId=${selected.id}`}>受付画面へ</Link>}</div>
    {events.length===0?<div className="empty-state"><h2>担当するイベントがありません</h2><p>管理者に、イベントの受付係への選定を依頼してください。</p></div>:<>
      <form className="reception-filter"><select name="event" defaultValue={selected?.id} aria-label="イベント">{events.map(e=><option key={e.id} value={e.id}>{e.eventDate.toLocaleDateString("ja-JP",{timeZone:"Asia/Tokyo",month:"numeric",day:"numeric"})}　{e.name}</option>)}</select><input name="q" defaultValue={q.q} placeholder="氏名・フリガナ・チケット番号"/><button>表示</button></form>
      {view&&<><p className="reception-counts">受付済み <strong>{view.checkedIn}</strong> ／ 全 <strong>{view.total}</strong> 名（未受付 {view.total-view.checkedIn} 名）</p>
        <div className="participant-table-wrap"><table className="participant-table reception-table"><thead><tr><th>参加者</th><th>チケット</th><th>入金</th><th>受付</th></tr></thead><tbody>
          {view.rows.map(r=><tr key={r.ticketNumber}><td><strong>{r.name}</strong><small>{r.nameKana}</small></td><td><code>{r.ticketNumber}</code></td><td><span className={`payment-chip payment-${r.paymentStatus.toLowerCase()}`}>{pay[r.paymentStatus]??r.paymentStatus}</span></td><td>{r.checkedInAt?<><strong className="in">受付済 {time(r.checkedInAt)}</strong>{r.exited&&<small>退出中（{r.exited}）</small>}</>:r.attendanceStatus==="ABSENT"?"欠席":<span className="not-yet">未受付</span>}</td></tr>)}
        </tbody></table>{view.rows.length===0&&<div className="empty-state"><h2>該当する参加者はいません</h2></div>}</div></>}
    </>}
  </main></>;
}
