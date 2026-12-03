import type {NotificationJob,NotificationType,Prisma} from "@prisma/client";
import {after} from "next/server";
import {db} from "@/server/db";
import {issueTicketToken,qrTokenSecret} from "@/features/tickets/token";
import {notificationMessage} from "./domain";
import {isExpiredTransactional,isStaleReminder,notificationRules} from "./schedule";
import {pushLineMessages,type LineMessage} from "./line";
import {QR_WITH_TICKET_TYPES,qrDeliverable,ticketQrImageUrl} from "./ticket-qr";

/** LINE通知を送信待ちに登録する。送る時刻が今(以前)なら、画面の応答のあとすぐに、この1件を送る(定期実行がなくても届く)。
 *  作った送信待ちのIDを返す。過去に溜まっている別の送信待ちは、ここでは一切送らない。 */
export async function queueParticipantNotification(tx:Prisma.TransactionClient,eventId:string,participantId:string,type:NotificationType,scheduledAt=new Date()){
  const job=await tx.notificationJob.create({data:{eventId,type,scheduledAt,payload:{participantId}}});
  if(scheduledAt.getTime()<=Date.now()+1000)kickLineDelivery([job.id]);
  return job.id;
}
/** 応答を返したあとに、指定した送信待ちだけを送る。リクエストの外(テスト・定期実行)では何もしない。 */
export function kickLineDelivery(jobIds:string[]){
  try{after(async()=>{try{await deliverNotificationJobs(jobIds)}catch(e){console.error("[line-delivery]",e)}})}catch{/* request scope なし */}
}

export async function createReminderJobs(now=new Date()){const events=await db.event.findMany({where:{lineNotifications:true,status:"PUBLISHED",startTime:{gt:now}},include:{registrations:{where:{attendanceStatus:{not:"CANCELLED"}},select:{participantId:true}}}});let created=0;for(const event of events){const rules=notificationRules(event,event);for(const rule of rules){if(!rule.enabled||rule.scheduledAt<=now)continue;for(const registration of event.registrations){const existing=await db.notificationJob.findFirst({where:{eventId:event.id,type:rule.type,status:"PENDING",payload:{equals:{participantId:registration.participantId}}}});if(existing){if(existing.scheduledAt.getTime()!==rule.scheduledAt.getTime())await db.notificationJob.update({where:{id:existing.id},data:{scheduledAt:rule.scheduledAt}})}else{await db.notificationJob.create({data:{eventId:event.id,type:rule.type,scheduledAt:rule.scheduledAt,payload:{participantId:registration.participantId}}});created++}}}}return created}

export type JobOutcome="sent"|"failed"|"skipped"|"not_connected"|"ignored";
const participantOf=(job:Pick<NotificationJob,"payload">)=>typeof job.payload==="object"&&job.payload&&!Array.isArray(job.payload)&&"participantId" in job.payload?String((job.payload as {participantId:unknown}).participantId):"";

/** 送信待ち1件を送る。leaveUnconnected: LINE未連携なら、送信待ちのまま触らない(操作直後の送信で使う。あとで連携したら送れる)。 */
async function sendJob(job:NotificationJob,opts:{leaveUnconnected?:boolean}={}):Promise<JobOutcome>{
  const participantId=participantOf(job);
  const data=await db.eventRegistration.findUnique({where:{eventId_participantId:{eventId:job.eventId,participantId}},include:{participant:true,event:true,ticket:true}});
  if(data&&opts.leaveUnconnected&&(!data.participant.lineConnected||!data.participant.lineUserId))return "not_connected";
  const claimed=await db.notificationJob.updateMany({where:{id:job.id,status:"PENDING"},data:{status:"PROCESSING",attempts:{increment:1}}});
  if(!claimed.count)return "ignored"; // ほかの処理が先に送っている
  if(!data){await db.notificationJob.update({where:{id:job.id},data:{status:"FAILED"}});return "failed"}
  // 送ってはいけない・意味がなくなった通知は取り消す: 開催に間に合わない案内、長く残った申込・入金の案内、キャンセル済みの申込、入金済みへの未入金の催促
  const cancelled=isStaleReminder({type:job.type,scheduledAt:job.scheduledAt,eventStart:data.event.startTime})
    ||isExpiredTransactional({type:job.type,scheduledAt:job.scheduledAt})
    ||data.attendanceStatus==="CANCELLED"
    ||(job.type==="PAYMENT_REMINDER"&&data.ticket?.paymentStatus==="PAID");
  if(cancelled){await db.notificationJob.update({where:{id:job.id},data:{status:"CANCELLED"}});return "skipped"}
  const ticketUrl=data.ticket?`${process.env.NEXT_PUBLIC_APP_URL}/ticket/${issueTicketToken(data.ticket.id,data.ticket.qrTokenVersion,qrTokenSecret())}`:undefined;
  const message=notificationMessage(job.type,{name:data.participant.name,eventName:data.event.name,startTime:data.event.startTime,receptionStartTime:data.event.receptionStartTime,venueName:data.event.venueName,ticketUrl,beforeStartMinutes:data.event.beforeStartNotificationMinutes});
  const messages:LineMessage[]=[{type:"text",text:message}];
  // 有効なチケットを持つ人には、QRコードの画像も一緒に送る(タップせずにそのまま受付で見せられる)
  const image=QR_WITH_TICKET_TYPES.has(job.type)&&qrDeliverable(data.ticket)?ticketQrImageUrl(data.ticket!.id,data.ticket!.qrTokenVersion):null;
  if(image)messages.push({type:"image",originalContentUrl:image,previewImageUrl:image});
  try{
    if(!data.participant.lineConnected||!data.participant.lineUserId)throw new Error("PARTICIPANT_NOT_CONNECTED_TO_LINE");
    await pushLineMessages(data.participant.lineUserId,messages);
    await db.$transaction([db.notificationLog.create({data:{participantId,eventId:job.eventId,type:job.type,message:image?`${message}\n（QRコード画像つき）`:message,status:"SENT",sentAt:new Date()}}),db.notificationJob.update({where:{id:job.id},data:{status:"SENT"}})]);
    return "sent";
  }catch(error){
    const errorMessage=error instanceof Error?error.message:"UNKNOWN_ERROR";
    await db.$transaction([db.notificationLog.create({data:{participantId,eventId:job.eventId,type:job.type,message,status:"FAILED",errorMessage}}),db.notificationJob.update({where:{id:job.id},data:{status:job.attempts+1>=3?"FAILED":"PENDING",scheduledAt:new Date(Date.now()+15*60*1000)}})]);
    return "failed";
  }
}

/** 指定した送信待ちだけを、いま送る(操作の直後・画面の「LINEに送る」ボタン用)。LINE未連携の人の送信待ちは、そのまま残す。 */
export async function deliverNotificationJobs(ids:string[]):Promise<JobOutcome[]>{
  if(ids.length===0)return [];
  const jobs=await db.notificationJob.findMany({where:{id:{in:ids},status:"PENDING",scheduledAt:{lte:new Date(Date.now()+1000)}},orderBy:{createdAt:"asc"}});
  const out:JobOutcome[]=[];
  for(const job of jobs)out.push(await sendJob(job,{leaveUnconnected:true}));
  return out;
}

/** 定期実行用: 送る時刻を過ぎた送信待ちを順に送る。 */
export async function processDueNotificationJobs(limit=50){
  const jobs=await db.notificationJob.findMany({where:{status:"PENDING",scheduledAt:{lte:new Date()}},orderBy:{scheduledAt:"asc"},take:limit});
  let sent=0,failed=0,skipped=0;
  for(const job of jobs){const r=await sendJob(job);if(r==="sent")sent++;else if(r==="failed")failed++;else if(r==="skipped")skipped++}
  return {processed:sent+failed,sent,failed,skipped};
}
