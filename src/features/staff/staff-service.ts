import {hash} from "bcryptjs";
import {Prisma} from "@prisma/client";
import {db} from "@/server/db";
import {retryTransient} from "@/server/transient";
import {resolveRosterActor,type Actor} from "@/features/roster/backfill-service";
import {deletedEmailFor,describeChange,diffStaff,isDeletedEmail,parseStaffInput,ROLE_LABEL,staffRuleError,STAFF_ROLES,type Change,type StaffRole,type StaffValues} from "./staff-domain";
type Tx=Prisma.TransactionClient;
class Fail extends Error{constructor(readonly code:string,readonly fieldErrors?:Record<string,string>){super(code)}}
export type StaffResult<T extends object=object>=({ok:true}&T)|{ok:false;error:string;fieldErrors?:Record<string,string>};
const serializable={isolationLevel:Prisma.TransactionIsolationLevel.Serializable};

async function requireAdmin(user:Actor){
  const who=await resolveRosterActor(db,user);
  return who.role==="SUPER_ADMIN"?who:null;
}
const isUniqueEmail=(e:unknown)=>e instanceof Prisma.PrismaClientKnownRequestError&&e.code==="P2002";
async function run<T extends object>(work:()=>Promise<StaffResult<T>>):Promise<StaffResult<T>>{
  try{return await retryTransient(work)}
  catch(e){
    if(e instanceof Fail)return {ok:false,error:e.code,fieldErrors:e.fieldErrors};
    if(isUniqueEmail(e))return {ok:false,error:"email_taken"};
    if(e instanceof Prisma.PrismaClientKnownRequestError&&e.code==="P2034")return {ok:false,error:"conflict"};
    if(e instanceof Prisma.PrismaClientKnownRequestError&&e.code==="P2003")return {ok:false,error:"fk_blocked"};
    throw e;
  }
}

export type StaffAccount={id:string;name:string;email:string;role:StaffRole;status:string;phone:string|null;profileActive:boolean|null;managedEvents:number;archived:boolean;createdAt:Date};
const accountSelect={id:true,name:true,email:true,role:true,status:true,createdAt:true,staffProfile:{select:{phone:true,active:true}},_count:{select:{managedEvents:true}}} as const;
type Row=Prisma.UserGetPayload<{select:typeof accountSelect}>;
const toAccount=(u:Row):StaffAccount=>({id:u.id,name:u.name,email:u.email,role:u.role as StaffRole,status:u.status,phone:u.staffProfile?.phone??null,profileActive:u.staffProfile?.active??null,managedEvents:u._count.managedEvents,archived:isDeletedEmail(u.email),createdAt:u.createdAt});

/** スタッフ(システム管理者・イベント管理者・受付スタッフ)の一覧。参加者のアカウントは含めない。 */
export async function listStaffAccounts(client:Tx|typeof db=db):Promise<StaffAccount[]>{
  const rows=await client.user.findMany({where:{role:{in:[...STAFF_ROLES]}},select:accountSelect,orderBy:[{createdAt:"asc"}]}); // スタッフは多くても数十人。上限を付けて黙って切り捨てることはしない
  return rows.map(toAccount);
}
export async function getStaffAccount(id:string,client:Tx|typeof db=db):Promise<StaffAccount|null>{
  const u=await client.user.findFirst({where:{id,role:{in:[...STAFF_ROLES]}},select:accountSelect});
  return u?toAccount(u):null;
}
/** 担当イベントの引き継ぎ先にできる人(有効なシステム管理者・イベント管理者。削除済みは除く)。 */
export async function listHandoverCandidates(exceptId:string,client:Tx|typeof db=db){
  const rows=await client.user.findMany({where:{id:{not:exceptId},status:"ACTIVE",role:{in:["SUPER_ADMIN","EVENT_MANAGER"]},NOT:{email:{endsWith:"@deleted.invalid"}}},select:{id:true,name:true,role:true},orderBy:{name:"asc"}});
  return rows.map(r=>({id:r.id,name:r.name,role:r.role as StaffRole}));
}
const activeAdminCount=(tx:Tx)=>tx.user.count({where:{role:"SUPER_ADMIN",status:"ACTIVE",NOT:{email:{endsWith:"@deleted.invalid"}}}});

async function handover(tx:Tx,fromId:string,toId:string|undefined,actorId:string,reason:string){
  const count=await tx.event.count({where:{managerId:fromId}});
  if(count===0)return 0;
  if(!toId)throw new Fail("needs_handover");
  const target=await tx.user.findUnique({where:{id:toId},select:{id:true,status:true,role:true,email:true}});
  if(!target||target.id===fromId||target.status!=="ACTIVE"||!["SUPER_ADMIN","EVENT_MANAGER"].includes(target.role)||isDeletedEmail(target.email))throw new Fail("bad_handover");
  await tx.event.updateMany({where:{managerId:fromId},data:{managerId:toId}});
  await tx.auditLog.create({data:{actorId,action:"STAFF_EVENTS_HANDED_OVER",entityType:"User",entityId:fromId,before:{managerId:fromId},after:{managerId:toId,events:count,reason}}});
  return count;
}

/** スタッフを登録する(システム管理者のみ)。役割を選べる。仮パスワードは12文字以上。 */
export async function createStaffAccount(user:Actor,raw:Record<string,unknown>):Promise<StaffResult<{userId:string}>>{
  const actor=await requireAdmin(user);
  if(!actor)return {ok:false,error:"forbidden"};
  const p=parseStaffInput(raw,{requirePassword:true});
  if(!p.ok)return {ok:false,error:"invalid",fieldErrors:p.errors};
  const passwordHash=await hash(p.password!,12);
  return run(async()=>db.$transaction(async tx=>{
    const dupe=await tx.user.findUnique({where:{email:p.values.email},select:{id:true}});
    if(dupe)throw new Fail("email_taken");
    const u=await tx.user.create({data:{name:p.values.name,email:p.values.email,passwordHash,role:p.values.role,status:"ACTIVE",staffProfile:{create:{displayName:p.values.name,phone:p.values.phone}}}});
    await tx.auditLog.create({data:{actorId:actor.id,action:"STAFF_CREATED",entityType:"User",entityId:u.id,after:{name:u.name,email:u.email,role:u.role,phone:p.values.phone}}});
    return {ok:true as const,userId:u.id};
  },serializable));
}

async function loadTarget(tx:Tx,id:string){
  const u=await tx.user.findFirst({where:{id,role:{in:[...STAFF_ROLES]}},select:accountSelect});
  if(!u||isDeletedEmail(u.email))throw new Fail("not_found");
  return toAccount(u);
}

/** スタッフの登録内容(氏名・メール・役割・電話・パスワード)を修正する。担当イベントがある人を受付スタッフにするときは、引き継ぎ先が必要。 */
export async function updateStaffAccount(user:Actor,input:{userId:string;fields:Record<string,unknown>;handoverTo?:string;memo?:string}):Promise<StaffResult<{changes:Change[]}>>{
  const actor=await requireAdmin(user);
  if(!actor)return {ok:false,error:"forbidden"};
  const p=parseStaffInput(input.fields,{requirePassword:false});
  if(!p.ok)return {ok:false,error:"invalid",fieldErrors:p.errors};
  const memo=(input.memo??"").trim().slice(0,300);
  const passwordHash=p.password?await hash(p.password,12):null;
  return run(async()=>db.$transaction(async tx=>{
    const cur=await loadTarget(tx,input.userId);
    const before:StaffValues={name:cur.name,email:cur.email,role:cur.role,phone:cur.phone};
    const changes=diffStaff(before,p.values,Boolean(passwordHash));
    if(changes.length===0)throw new Fail("no_change");
    const rule=staffRuleError({op:"UPDATE",self:cur.id===actor.id,currentRole:cur.role,currentStatus:cur.status,newRole:p.values.role,activeAdmins:await activeAdminCount(tx),managedEvents:cur.managedEvents,hasHandover:Boolean(input.handoverTo)});
    if(rule)throw new Fail(rule);
    if(p.values.email!==cur.email){const dupe=await tx.user.findUnique({where:{email:p.values.email},select:{id:true}});if(dupe&&dupe.id!==cur.id)throw new Fail("email_taken")}
    const needHandover=cur.role!=="RECEPTION_STAFF"&&p.values.role==="RECEPTION_STAFF"&&cur.managedEvents>0;
    if(needHandover)await handover(tx,cur.id,input.handoverTo,actor.id,"役割の変更");
    await tx.user.update({where:{id:cur.id},data:{name:p.values.name,email:p.values.email,role:p.values.role,...(passwordHash?{passwordHash}:{})}});
    await tx.staffProfile.upsert({where:{userId:cur.id},update:{displayName:p.values.name,phone:p.values.phone},create:{userId:cur.id,displayName:p.values.name,phone:p.values.phone}});
    await tx.auditLog.create({data:{actorId:actor.id,action:"STAFF_UPDATED",entityType:"User",entityId:cur.id,before:before as Prisma.InputJsonValue,after:{changes,memo,handedOverEvents:needHandover?cur.managedEvents:0} as unknown as Prisma.InputJsonValue}});
    return {ok:true as const,changes};
  },serializable));
}

/** 利用の停止・再開。停止中はログインできず、ログイン中の人も次の操作から使えなくなる。 */
export async function setStaffStatus(user:Actor,input:{userId:string;status:"ACTIVE"|"SUSPENDED";memo?:string}):Promise<StaffResult<{status:string}>>{
  const actor=await requireAdmin(user);
  if(!actor)return {ok:false,error:"forbidden"};
  if(input.status!=="ACTIVE"&&input.status!=="SUSPENDED")return {ok:false,error:"invalid"};
  const memo=(input.memo??"").trim().slice(0,300);
  return run(async()=>db.$transaction(async tx=>{
    const cur=await loadTarget(tx,input.userId);
    if(cur.status===input.status)throw new Fail("no_change");
    if(input.status==="SUSPENDED"){
      const rule=staffRuleError({op:"SUSPEND",self:cur.id===actor.id,currentRole:cur.role,currentStatus:cur.status,activeAdmins:await activeAdminCount(tx),managedEvents:cur.managedEvents,hasHandover:true});
      if(rule)throw new Fail(rule);
    }
    await tx.user.update({where:{id:cur.id},data:{status:input.status}});
    await tx.staffProfile.updateMany({where:{userId:cur.id},data:{active:input.status==="ACTIVE"}});
    if(input.status==="SUSPENDED")await tx.session.deleteMany({where:{userId:cur.id}});
    await tx.auditLog.create({data:{actorId:actor.id,action:input.status==="SUSPENDED"?"STAFF_SUSPENDED":"STAFF_RESUMED",entityType:"User",entityId:cur.id,before:{status:cur.status},after:{status:input.status,memo,changes:[{field:"status",label:"状態",before:cur.status,after:input.status}]} as unknown as Prisma.InputJsonValue}});
    return {ok:true as const,status:input.status};
  },serializable));
}

/** その人の「記録」が残っているか。操作した記録(受付・入金・帳簿の編集・集金・送金・監査ログなど)や担当の割当があれば、完全に消すと履歴が壊れる。 */
async function hasFootprint(tx:Tx,userId:string){
  const profile=await tx.staffProfile.findUnique({where:{userId},select:{id:true}});
  const counts=await Promise.all([
    tx.auditLog.count({where:{actorId:userId}}),tx.checkin.count({where:{checkedInBy:userId}}),tx.checkout.count({where:{checkedOutBy:userId}}),
    tx.payment.count({where:{confirmedBy:userId}}),tx.ledgerRevision.count({where:{editedBy:userId}}),tx.collectionReceipt.count({where:{collectorId:userId}}),
    tx.remittance.count({where:{OR:[{senderId:userId},{recipientId:userId}]}}),tx.expenseSettlement.count({where:{custodyCollectorId:userId}}),
    tx.ticketTransfer.count({where:{transferredBy:userId}}),tx.ticket.count({where:{collectorId:userId}}),
    profile?tx.ticketAllocation.count({where:{staffId:profile.id}}):Promise.resolve(0),profile?tx.ticket.count({where:{introducerStaffId:profile.id}}):Promise.resolve(0),
  ]);
  return counts.some(n=>n>0);
}

/** スタッフを削除する。記録がない人は完全に削除。記録が残っている人は「削除済み」にする(ログイン不可・一覧から非表示・メールアドレスを解放。名前と過去の記録は残る)。 */
export async function deleteStaffAccount(user:Actor,input:{userId:string;handoverTo?:string;memo?:string}):Promise<StaffResult<{mode:"DELETED"|"ARCHIVED"}>>{
  const actor=await requireAdmin(user);
  if(!actor)return {ok:false,error:"forbidden"};
  const memo=(input.memo??"").trim().slice(0,300);
  type Done={mode:"DELETED"|"ARCHIVED"};
  const attempt=(forceArchive:boolean):Promise<StaffResult<Done>>=>run<Done>(async()=>db.$transaction(async (tx):Promise<StaffResult<Done>>=>{
    const cur=await loadTarget(tx,input.userId);
    const rule=staffRuleError({op:"DELETE",self:cur.id===actor.id,currentRole:cur.role,currentStatus:cur.status,activeAdmins:await activeAdminCount(tx),managedEvents:cur.managedEvents,hasHandover:Boolean(input.handoverTo)});
    if(rule)throw new Fail(rule);
    const handed=await handover(tx,cur.id,input.handoverTo,actor.id,"スタッフの削除");
    const snapshot={name:cur.name,email:cur.email,role:cur.role,status:cur.status,phone:cur.phone};
    const archive=forceArchive||await hasFootprint(tx,cur.id);
    if(!archive){
      await tx.user.delete({where:{id:cur.id}});
      await tx.auditLog.create({data:{actorId:actor.id,action:"STAFF_DELETED",entityType:"User",entityId:cur.id,before:snapshot as Prisma.InputJsonValue,after:{memo,handedOverEvents:handed} as Prisma.InputJsonValue}});
      return {ok:true as const,mode:"DELETED" as const};
    }
    await tx.user.update({where:{id:cur.id},data:{status:"SUSPENDED",passwordHash:null,email:deletedEmailFor(cur.id)}});
    await tx.staffProfile.updateMany({where:{userId:cur.id},data:{active:false}});
    await tx.session.deleteMany({where:{userId:cur.id}});
    await tx.account.deleteMany({where:{userId:cur.id}});
    await tx.eventStaff.deleteMany({where:{userId:cur.id}});
    await tx.eventRoleAssignment.updateMany({where:{userId:cur.id},data:{active:false}});
    await tx.auditLog.create({data:{actorId:actor.id,action:"STAFF_ARCHIVED",entityType:"User",entityId:cur.id,before:snapshot as Prisma.InputJsonValue,after:{memo,handedOverEvents:handed,reason:"記録が残っているため、完全には削除せず「削除済み」にした"} as Prisma.InputJsonValue}});
    return {ok:true as const,mode:"ARCHIVED" as const};
  },serializable));
  const first=await attempt(false);
  // 想定外の関連データが残っていて完全削除できなかったときは、「削除済み」にする
  if(!first.ok&&first.error==="fk_blocked")return attempt(true);
  return first;
}

export type StaffHistoryRow={id:string;at:Date;actor:string|null;action:string;summary:string[];memo:string};
/** そのスタッフに対する、登録・修正・停止・削除などの履歴(新しい順)。 */
export async function listStaffHistory(userId:string,take=50,client:Tx|typeof db=db):Promise<StaffHistoryRow[]>{
  const rows=await client.auditLog.findMany({where:{entityType:"User",entityId:userId,action:{startsWith:"STAFF_"}},orderBy:{createdAt:"desc"},take,include:{actor:{select:{name:true}}}});
  return rows.map(r=>{
    const after=(r.after??{}) as {changes?:Change[];memo?:string;name?:string;email?:string;role?:string;events?:number;reason?:string};
    const summary=r.action==="STAFF_CREATED"?[`登録（${ROLE_LABEL[after.role as StaffRole]??after.role??""}）`]:r.action==="STAFF_DELETED"?["削除"]:r.action==="STAFF_ARCHIVED"?["削除済みにした（記録が残っているため）"]:r.action==="STAFF_EVENTS_HANDED_OVER"?[`担当イベント${after.events??0}件を引き継ぎ`]:(after.changes??[]).map(describeChange);
    return {id:r.id,at:r.createdAt,actor:r.actor?.name??null,action:r.action,summary,memo:after.memo??after.reason??""};
  });
}
