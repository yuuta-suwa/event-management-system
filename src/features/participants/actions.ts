"use server";
import {createHash,randomBytes} from "node:crypto";
import {redirect} from "next/navigation";
import {db} from "@/server/db";
import {isLocalDemo} from "@/server/authz";
import {queueParticipantNotification} from "@/features/notifications/service";
import {kickEmailDelivery,queueTicketEmail} from "@/features/email/service";
import {kickAdminRegistrationNotice} from "@/features/admin-notify/service";
import {issueRegistrationToken} from "./registration-token";
import {qrTokenSecret} from "@/features/tickets/token";
import {generateLineLinkCode} from "./line-link-code";
import {registrationSchema,type RegistrationInput} from "./schema";
export type RegistrationState={message?:string;errors?:Record<string,string[]>;values?:Record<string,string>};
const fieldNames=["name","nameKana","phone","email","quantity","gender","age","occupation","referrerName","snsContact","notes"] as const;
const keepValues=(formData:FormData)=>Object.fromEntries(fieldNames.map(k=>[k,String(formData.get(k)??"")]));
const registrationErrors:Record<string,string>={EVENT_NOT_AVAILABLE:"このイベントは現在お申し込みを受け付けていません。",EVENT_FULL:"申し訳ありません。満席のためお申し込みできません。",ALLOCATION_FULL:"この紹介枠の残りが足りません。枚数を減らすか、主催者へお問い合わせください。"};
const isTransient=(e:unknown)=>typeof e==="object"&&e!==null&&"code" in e&&["P2028","P2034","P2024","P1001","P1002","P1008","P1017"].includes((e as {code:string}).code);
async function createRegistration(input:RegistrationInput){return db.$transaction(async tx=>{const event=await tx.event.findFirst({where:{id:input.eventId,status:"PUBLISHED"},select:{capacity:true,price:true,lineNotifications:true,unpaidReminderEnabled:true}});if(!event)throw new Error("EVENT_NOT_AVAILABLE");const reserved=await tx.ticket.count({where:{eventId:input.eventId,status:{notIn:["CANCELLED","EXPIRED"]}}});if(reserved+input.quantity>event.capacity)throw new Error("EVENT_FULL");const allocation=input.referralCode?await tx.ticketAllocation.findFirst({where:{eventId:input.eventId,referralCode:input.referralCode}}):null;if(allocation&&allocation.assignedQuantity+input.quantity>allocation.allocatedQuantity)throw new Error("ALLOCATION_FULL");let participant=await tx.participant.findFirst({where:{OR:[{email:input.email.toLowerCase()},{phone:input.phone}]}});const data={name:input.name,nameKana:input.nameKana,phone:input.phone,email:input.email.toLowerCase(),gender:input.gender||null,age:input.age===""||input.age===undefined?null:Number(input.age),occupation:input.occupation||null,referrerName:input.referrerName||null,snsContact:input.snsContact||null,notes:input.notes||null};participant=participant?await tx.participant.update({where:{id:participant.id},data}):await tx.participant.create({data:{...data,lineLinkCode:generateLineLinkCode()}});const duplicate=await tx.eventRegistration.findUnique({where:{eventId_participantId:{eventId:input.eventId,participantId:participant.id}}});if(duplicate&&duplicate.attendanceStatus!=="CANCELLED")return {registrationId:duplicate.id,duplicate:true};const order=input.quantity>1?await tx.ticketOrder.create({data:{eventId:input.eventId,buyerParticipantId:participant.id,allocationId:allocation?.id,quantity:input.quantity}}):null;const makeTicketData=()=>({eventId:input.eventId,allocationId:allocation?.id,participantId:participant.id,introducerStaffId:allocation?.staffId,orderId:order?.id,ticketNumber:`EV-${Date.now().toString(36).toUpperCase()}-${randomBytes(3).toString("hex").toUpperCase()}`,qrTokenHash:createHash("sha256").update(randomBytes(32).toString("base64url")).digest("hex")});const ticket=await tx.ticket.create({data:makeTicketData()});const source=input.referralCode?"STAFF_REFERRAL":"WEB";const registration=duplicate?await tx.eventRegistration.update({where:{id:duplicate.id},data:{ticketId:ticket.id,attendanceStatus:"APPLIED",applicationSource:source,appliedAt:new Date()}}):await tx.eventRegistration.create({data:{eventId:input.eventId,participantId:participant.id,ticketId:ticket.id,applicationSource:source}});for(let i=1;i<input.quantity;i++)await tx.ticket.create({data:{...makeTicketData(),claimed:false}});if(allocation)await tx.ticketAllocation.update({where:{id:allocation.id},data:{assignedQuantity:{increment:input.quantity}}});if(event.lineNotifications){await queueParticipantNotification(tx,input.eventId,participant.id,"APPLICATION");if(event.unpaidReminderEnabled)await queueParticipantNotification(tx,input.eventId,participant.id,"PAYMENT_REMINDER",new Date(Date.now()+3*24*60*60*1000))}await queueTicketEmail(tx,{kind:"REGISTRATION_COMPLETE",ticketId:ticket.id});await tx.auditLog.create({data:{action:duplicate?"PUBLIC_REGISTRATION_REAPPLIED":"PUBLIC_REGISTRATION_CREATED",entityType:"EventRegistration",entityId:registration.id,...(duplicate?{before:{attendanceStatus:"CANCELLED",ticketId:duplicate.ticketId}}:{}),after:{eventId:input.eventId,participantId:participant.id,ticketNumber:ticket.ticketNumber,quantity:input.quantity}}});return {registrationId:registration.id,duplicate:false,reapplied:Boolean(duplicate),ticketId:ticket.id}})}
export async function registerParticipant(_:RegistrationState,formData:FormData):Promise<RegistrationState>{
  const values=keepValues(formData);
  const parsed=registrationSchema.safeParse(Object.fromEntries(formData));
  if(!parsed.success)return {message:"入力内容を確認してください。",errors:parsed.error.flatten().fieldErrors,values};
  const input=parsed.data;
  if(isLocalDemo())redirect(`/apply/${input.eventId}/complete?demo=1`);
  let result:{registrationId:string;duplicate:boolean;reapplied?:boolean;ticketId?:string};
  try{
    try{result=await createRegistration(input)}
    // サーバー/DBが冷えている最初の1回は時間切れになることがある。申込は重複防止済み(同一イベント・同一参加者は1件)なので、1回だけ自動で再試行する。
    catch(e){if(!isTransient(e))throw e;result=await createRegistration(input)}
  }catch(e){
    const known=e instanceof Error?registrationErrors[e.message]:undefined;
    if(!known)console.error("registerParticipant failed",e);
    return {message:known??"ただいま混み合っています。入力内容はそのまま残っています。もう一度「参加を申し込む」を押してください。",values};
  }
  kickEmailDelivery();if(!result.duplicate)kickAdminRegistrationNotice(result.registrationId,input.quantity,result.reapplied?result.ticketId:undefined);const myToken=issueRegistrationToken(result.registrationId,qrTokenSecret());redirect(`/apply/${input.eventId}/complete?mine=${myToken}${result.duplicate?"&duplicate=1":""}`)
}
