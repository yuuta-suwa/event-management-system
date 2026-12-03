import {after} from "next/server";
import {db} from "@/server/db";
import {deliverNotificationJobs} from "./service";
import {qrDeliverable} from "./ticket-qr";
export type LineTicketOutcome="sent"|"failed"|"not_connected"|"not_ready"|"limit";
export const LINE_TICKET_DAILY_LIMIT=5;
/** チケット(QR)を、いまLINEで送る(管理者の「再送」・本人の「LINEに送る」)。明示の操作なので、イベントの自動通知がオフでも送る。
 *  送れるのは、本人に登録済み・入金済み・有効なチケットで、LINE連携(友だち追加)している人だけ。同じ人への送信は24時間に5回まで。 */
export async function sendTicketToLineNow(ticketId:string):Promise<LineTicketOutcome>{
  const t=await db.ticket.findUnique({where:{id:ticketId},include:{participant:true,registration:true}});
  if(!t||!t.registration||t.registration.participantId!==t.participantId||t.registration.attendanceStatus==="CANCELLED"||!qrDeliverable(t))return "not_ready";
  if(!t.participant.lineConnected||!t.participant.lineUserId)return "not_connected";
  const sent=await db.notificationLog.count({where:{participantId:t.participantId,eventId:t.eventId,type:"TICKET",status:"SENT",sentAt:{gte:new Date(Date.now()-24*60*60*1000)}}});
  if(sent>=LINE_TICKET_DAILY_LIMIT)return "limit";
  const pending=await db.notificationJob.findFirst({where:{eventId:t.eventId,type:"TICKET",status:"PENDING",payload:{equals:{participantId:t.participantId}}},orderBy:{createdAt:"desc"}});
  // 長く残っていた送信待ちは使わず、新しく作る(古いものは送らない決まりのため)
  const fresh=pending&&pending.scheduledAt.getTime()>Date.now()-60*60*1000?pending:null;
  const job=fresh??await db.notificationJob.create({data:{eventId:t.eventId,type:"TICKET",scheduledAt:new Date(),payload:{participantId:t.participantId}}});
  const [outcome]=await deliverNotificationJobs([job.id]);
  if(outcome==="sent")return "sent";
  if(outcome==="ignored"){const again=await db.notificationJob.findUnique({where:{id:job.id}});return again?.status==="SENT"||again?.status==="PROCESSING"?"sent":"failed"}
  return "failed";
}
export const LINE_TICKET_MESSAGE:Record<LineTicketOutcome,string>={
  sent:"LINEにもQRコードを送りました。",
  failed:"LINEへの送信に失敗しました（LINEの状態をご確認ください）。",
  not_connected:"この方はLINE連携していないため、LINEには送っていません。",
  not_ready:"受付前の有効なチケットではないため、LINEには送っていません。",
  limit:"LINEへの送信は24時間に5回までです。",
};

/** LINE連携ができた直後: これから開催・開催中のイベントの有効なチケットを持っていれば、QRを送る(入金のあとに連携した方にも届くように)。
 *  終了したイベントや過去の記録として入力したチケットは送らない。 */
export async function sendUpcomingTicketsAfterLink(participantId:string){
  const tickets=await db.ticket.findMany({where:{participantId,claimed:true,paymentStatus:"PAID",status:"ACTIVE",event:{endTime:{gte:new Date()},status:{notIn:["CANCELLED","COMPLETED"]}},registration:{is:{participantId,attendanceStatus:{not:"CANCELLED"}}}},select:{id:true},orderBy:{createdAt:"desc"},take:3});
  const results:LineTicketOutcome[]=[];
  for(const t of tickets)results.push(await sendTicketToLineNow(t.id));
  return results;
}
export function kickTicketsAfterLink(participantId:string){
  try{after(async()=>{try{await sendUpcomingTicketsAfterLink(participantId)}catch(e){console.error("[line-ticket-after-link]",e)}})}catch{/* request scope なし */}
}
