import {createHash,randomBytes} from "node:crypto";
import {Prisma} from "@prisma/client";
import {db} from "@/server/db";
import {retryTransient} from "@/server/transient";
import {canManageRoster,resolveRosterActor,type Actor} from "@/features/roster/backfill-service";
import {normalizeReason} from "@/features/roster/edit-domain";
import {planQuantityChange,summarizeQuantity,type ChangedBy,type QuantitySummary,type QtyTicket} from "./quantity-domain";
type Tx=Prisma.TransactionClient;
class Fail extends Error{constructor(readonly code:string){super(code)}}

const newTicketNumber=()=>`EV-${Date.now().toString(36).toUpperCase()}-${randomBytes(3).toString("hex").toUpperCase()}`;
const randomHash=()=>createHash("sha256").update(randomBytes(32).toString("base64url")).digest("hex");

export type QuantityResult={ok:true;kind:"ADD"|"REMOVE";before:number;after:number;ticketNumbers:string[]}|{ok:false;error:string};
export type QuantityInfo={registrationId:string;eventId:string;eventName:string;managerId:string;isBuyer:boolean;cancelled:boolean;checkedIn:boolean;summary:QuantitySummary;hasOrder:boolean};

async function loadScope(client:Tx|typeof db,registrationId:string){
  const reg=await client.eventRegistration.findUnique({where:{id:registrationId},include:{event:true,participant:{select:{id:true}},ticket:{include:{checkin:true}}}});
  if(!reg)return null;
  const order=reg.ticket?.orderId?await client.ticketOrder.findUnique({where:{id:reg.ticket.orderId}}):null;
  const tickets:QtyTicket[]=order?(await client.ticket.findMany({where:{orderId:order.id},select:{id:true,claimed:true,status:true,paymentStatus:true,createdAt:true}})):reg.ticket?[{id:reg.ticket.id,claimed:reg.ticket.claimed,status:reg.ticket.status,paymentStatus:reg.ticket.paymentStatus,createdAt:reg.ticket.createdAt}]:[];
  return {reg,order,tickets};
}
/** 画面用: この申込の購入枚数の内訳(購入者かどうか、有効な枚数、配布済み・配布前の数)。 */
export async function getQuantityInfo(client:Tx|typeof db,registrationId:string):Promise<QuantityInfo|null>{
  const s=await loadScope(client,registrationId);
  if(!s)return null;
  const {reg,order,tickets}=s;
  return {registrationId:reg.id,eventId:reg.eventId,eventName:reg.event.name,managerId:reg.event.managerId,hasOrder:Boolean(order),
    isBuyer:Boolean(reg.ticket)&&(!order||order.buyerParticipantId===reg.participantId),
    cancelled:reg.attendanceStatus==="CANCELLED"||!reg.ticket||["CANCELLED","EXPIRED"].includes(reg.ticket.status),
    checkedIn:Boolean(reg.ticket?.checkin),summary:summarizeQuantity(tickets)};
}

/** 配布前のチケットを取り消す。未入金は「キャンセル」、入金済み(管理者が返金として記録するとき)は「返金済み」。購入分(注文)の枚数と紹介枠も合わせて戻す。 */
export async function removeUnclaimedTickets(tx:Tx,input:{eventId:string;orderId:string;allocationId:string|null;price:number;items:{id:string;paid:boolean}[];recordRefund:boolean;confirmedBy:string|null}){
  const now=new Date();
  for(const it of input.items){
    if(it.paid&&input.recordRefund){
      const last=await tx.payment.findFirst({where:{ticketId:it.id,status:"PAID"},orderBy:{createdAt:"desc"},select:{amount:true}});
      await tx.payment.create({data:{ticketId:it.id,amount:last?.amount??input.price,paymentMethod:"BANK_TRANSFER",status:"REFUNDED",paidAt:now,confirmedBy:input.confirmedBy,confirmedAt:now}});
      await tx.ticket.update({where:{id:it.id},data:{status:"CANCELLED",cancelledAt:now,paymentStatus:"REFUNDED"}});
    }else if(it.paid){
      await tx.ticket.update({where:{id:it.id},data:{status:"CANCELLED",cancelledAt:now}}); // 入金済みのまま取消(本人のキャンセルと同じ扱い。返金は記録しない)
    }else{
      await tx.ticket.update({where:{id:it.id},data:{status:"CANCELLED",cancelledAt:now,paymentStatus:"CANCELLED"}});
    }
  }
  const n=input.items.length;
  if(n>0){
    await tx.ticketOrder.update({where:{id:input.orderId},data:{quantity:{decrement:n}}});
    if(input.allocationId){
      const a=await tx.ticketAllocation.findUnique({where:{id:input.allocationId},select:{assignedQuantity:true}});
      if(a)await tx.ticketAllocation.update({where:{id:input.allocationId},data:{assignedQuantity:Math.max(0,a.assignedQuantity-n)}});
    }
  }
}

type Who={by:"PARTICIPANT"}|{by:"ADMIN";user:Actor};
/** 購入枚数を変更する(本人=マイページ、または管理者)。理由・変更前後・誰がは監査ログ(TICKET_QUANTITY_CHANGED)に残る。
 *  メール・LINEなどの通知は送らない。管理者は理由が必須で、定員・紹介枠・申込期限を超えて変更できる。 */
export async function changeTicketQuantity(who:Who,input:{registrationId:string;target:unknown;reason?:unknown;refund?:boolean}):Promise<QuantityResult>{
  const by:ChangedBy=who.by;
  let actorId:string|null=null,reasonText="";
  if(who.by==="ADMIN"){
    const r=normalizeReason(input.reason);
    if(!r.ok)return {ok:false,error:r.error};
    reasonText=r.reason;
    const actor=await resolveRosterActor(db,who.user);
    const scope=await loadScope(db,input.registrationId);
    if(!scope)return {ok:false,error:"not_found"};
    if(!canManageRoster(actor,scope.reg.event))return {ok:false,error:"forbidden"};
    actorId=actor.id;
  }else if(typeof input.reason==="string")reasonText=input.reason.trim().slice(0,300);
  try{
    return await retryTransient(()=>db.$transaction(async tx=>{
      const s=await loadScope(tx,input.registrationId);
      if(!s)throw new Fail("not_found");
      const {reg,order,tickets}=s,ticket=reg.ticket;
      if(!ticket||reg.attendanceStatus==="CANCELLED"||["CANCELLED","EXPIRED"].includes(ticket.status))throw new Fail("cancelled");
      if(by==="PARTICIPANT"&&ticket.checkin)throw new Fail("checked_in");
      if(order&&order.buyerParticipantId!==reg.participantId)throw new Fail("not_buyer");
      const plan=planQuantityChange({by,tickets,target:input.target,refund:input.refund});
      if(!plan.ok)throw new Fail(plan.error);
      const before=summarizeQuantity(tickets).active;
      const numbers:string[]=[];
      if(plan.kind==="ADD"){
        if(by==="PARTICIPANT"){
          if(reg.event.status!=="PUBLISHED"||new Date()>reg.event.applicationDeadline)throw new Fail("closed_for_adding");
          const reserved=await tx.ticket.count({where:{eventId:reg.eventId,status:{notIn:["CANCELLED","EXPIRED"]}}});
          if(reserved+plan.count>reg.event.capacity)throw new Fail("event_full");
        }
        if(ticket.allocationId){
          const a=await tx.ticketAllocation.findUnique({where:{id:ticket.allocationId}});
          if(a&&by==="PARTICIPANT"&&a.assignedQuantity+plan.count>a.allocatedQuantity)throw new Fail("allocation_full");
        }
        let orderId=order?.id??null;
        if(order)await tx.ticketOrder.update({where:{id:order.id},data:{quantity:{increment:plan.count}}});
        else{
          // 1枚だけの申込に枚数を足す: 購入分(注文)を作って、いまのチケットを1枚目として結びつける
          const created=await tx.ticketOrder.create({data:{eventId:reg.eventId,buyerParticipantId:reg.participantId,allocationId:ticket.allocationId,quantity:1+plan.count,claimedCount:1}});
          orderId=created.id;
          await tx.ticket.update({where:{id:ticket.id},data:{orderId}});
        }
        for(let i=0;i<plan.count;i++){
          const t=await tx.ticket.create({data:{eventId:reg.eventId,allocationId:ticket.allocationId,participantId:reg.participantId,introducerStaffId:ticket.introducerStaffId,orderId,claimed:false,ticketNumber:newTicketNumber(),qrTokenHash:randomHash()}});
          numbers.push(t.ticketNumber);
        }
        if(ticket.allocationId)await tx.ticketAllocation.update({where:{id:ticket.allocationId},data:{assignedQuantity:{increment:plan.count}}});
      }else{
        if(!order)throw new Fail("below_distributed");
        await removeUnclaimedTickets(tx,{eventId:reg.eventId,orderId:order.id,allocationId:ticket.allocationId,price:reg.event.price,items:plan.remove,recordRefund:by==="ADMIN"&&Boolean(input.refund),confirmedBy:actorId});
        const rows=await tx.ticket.findMany({where:{id:{in:plan.remove.map(x=>x.id)}},select:{ticketNumber:true}});
        numbers.push(...rows.map(r=>r.ticketNumber));
      }
      const after=before+(plan.kind==="ADD"?plan.count:-plan.remove.length);
      await tx.auditLog.create({data:{actorId,action:"TICKET_QUANTITY_CHANGED",entityType:"EventRegistration",entityId:reg.id,before:{quantity:before},after:{changes:[{field:"quantity",label:"チケット枚数",before,after}],reason:reasonText,by,participantId:reg.participantId,eventId:reg.eventId,[plan.kind==="ADD"?"addedTickets":"removedTickets"]:numbers,refunded:plan.kind==="REMOVE"?plan.remove.filter(x=>x.paid&&Boolean(input.refund)&&by==="ADMIN").length:0} as Prisma.InputJsonValue}});
      return {ok:true as const,kind:plan.kind,before,after,ticketNumbers:numbers};
    },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}));
  }catch(error){
    if(error instanceof Fail)return {ok:false,error:error.code};
    if(error instanceof Prisma.PrismaClientKnownRequestError&&error.code==="P2034")return {ok:false,error:"conflict"};
    throw error;
  }
}
