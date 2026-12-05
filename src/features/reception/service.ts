import type {Prisma} from "@prisma/client";
import {db} from "@/server/db";
import {resolveRosterActor,canManageRoster,type Actor} from "@/features/roster/backfill-service";
import {canAccessEvent} from "@/server/permissions";
import {exitReasonLabel} from "@/features/checkins/exit-domain";
import {receptionSelectionError} from "./domain";

export type Receptionist={id:string;name:string;email:string;assigned:boolean;suspended:boolean};
/** 受付係の選定画面用: 受付スタッフの一覧と、このイベントでの選定状況。 */
export async function listReceptionCandidates(eventId:string):Promise<Receptionist[]>{
  const [users,assigned]=await Promise.all([
    db.user.findMany({where:{role:"RECEPTION_STAFF",NOT:{email:{endsWith:"@deleted.invalid"}}},select:{id:true,name:true,email:true,status:true},orderBy:{name:"asc"}}),
    db.eventStaff.findMany({where:{eventId},select:{userId:true}}),
  ]);
  const on=new Set(assigned.map(a=>a.userId));
  return users.filter(u=>u.status==="ACTIVE"||on.has(u.id)).map(u=>({id:u.id,name:u.name,email:u.email,assigned:on.has(u.id),suspended:u.status!=="ACTIVE"}));
}
export type AssignResult={ok:true;count:number}|{ok:false;error:"forbidden"|"not_found"|"too_few"|"bad_staff"};
/** イベントの受付係を選ぶ(2名以上)。受付スタッフ以外の担当割当(ほかの役割の人)は変えない。変更は監査ログに残る。 */
export async function setReceptionists(user:Actor,input:{eventId:string;userIds:string[]}):Promise<AssignResult>{
  const who=await resolveRosterActor(db,user);
  const event=await db.event.findUnique({where:{id:input.eventId},select:{id:true,managerId:true}});
  if(!event)return {ok:false,error:"not_found"};
  if(!canManageRoster(who,event))return {ok:false,error:"forbidden"};
  const ids=[...new Set(input.userIds.filter(Boolean))];
  const rule=receptionSelectionError(ids.length);
  if(rule)return {ok:false,error:rule};
  const valid=await db.user.count({where:{id:{in:ids},role:"RECEPTION_STAFF",status:"ACTIVE"}});
  if(valid!==ids.length)return {ok:false,error:"bad_staff"};
  await db.$transaction(async tx=>{
    const before=(await tx.eventStaff.findMany({where:{eventId:event.id,user:{role:"RECEPTION_STAFF"}},select:{userId:true}})).map(r=>r.userId).sort();
    await tx.eventStaff.deleteMany({where:{eventId:event.id,user:{role:"RECEPTION_STAFF"},userId:{notIn:ids}}});
    await tx.eventStaff.createMany({data:ids.map(userId=>({eventId:event.id,userId})),skipDuplicates:true});
    await tx.auditLog.create({data:{actorId:who.id,action:"EVENT_RECEPTION_ASSIGNED",entityType:"Event",entityId:event.id,before:{userIds:before} as Prisma.InputJsonValue,after:{userIds:[...ids].sort()} as Prisma.InputJsonValue}});
  });
  return {ok:true,count:ids.length};
}

export type RosterLine={ticketNumber:string;name:string;nameKana:string;paymentStatus:string;checkedInAt:Date|null;exited:string|null;attendanceStatus:string};
export type RosterView={event:{id:string;name:string;eventDate:Date};total:number;checkedIn:number;rows:RosterLine[]};
/** 受付で使う参加者名簿(確認専用)。氏名・フリガナ・チケット番号・入金・受付・退出だけ。電話番号・メールは出さない。
 *  見られるのは、システム管理者・そのイベントの管理者・受付係に選ばれた人。 */
export async function receptionRoster(user:{id:string;role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF"|"PARTICIPANT"},eventId:string,query=""):Promise<RosterView|null>{
  const event=await db.event.findUnique({where:{id:eventId},select:{id:true,name:true,eventDate:true,managerId:true,staff:{select:{userId:true}}}});
  if(!event||!canAccessEvent({role:user.role,userId:user.id,managerId:event.managerId,assignedUserIds:event.staff.map(s=>s.userId)}))return null;
  const q=query.normalize("NFKC").trim();
  const base:Prisma.TicketWhereInput={eventId,claimed:true,status:{notIn:["CANCELLED","EXPIRED"]},paymentStatus:{notIn:["CANCELLED","REFUNDED"]}};
  const [total,checkedIn,tickets]=await Promise.all([
    db.ticket.count({where:base}),db.ticket.count({where:{...base,checkin:{isNot:null}}}),
    db.ticket.findMany({where:{...base,...(q?{OR:[{participant:{name:{contains:q,mode:"insensitive"}}},{participant:{nameKana:{contains:q,mode:"insensitive"}}},{ticketNumber:{contains:q,mode:"insensitive"}}]}:{})},select:{ticketNumber:true,paymentStatus:true,participant:{select:{name:true,nameKana:true}},checkin:{select:{checkedInAt:true}},checkouts:{orderBy:{checkedOutAt:"desc"},take:1,select:{checkedOutAt:true,returnedAt:true,reasonCode:true}},registration:{select:{attendanceStatus:true}}},orderBy:[{participant:{nameKana:"asc"}},{ticketNumber:"asc"}],take:1000}),
  ]);
  return {event:{id:event.id,name:event.name,eventDate:event.eventDate},total,checkedIn,rows:tickets.map(t=>({ticketNumber:t.ticketNumber,name:t.participant.name,nameKana:t.participant.nameKana,paymentStatus:t.paymentStatus,checkedInAt:t.checkin?.checkedInAt??null,exited:t.checkouts[0]&&!t.checkouts[0].returnedAt?exitReasonLabel(t.checkouts[0].reasonCode):null,attendanceStatus:t.registration?.attendanceStatus??""}))};
}
