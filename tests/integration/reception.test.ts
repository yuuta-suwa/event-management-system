import {afterAll,beforeAll,describe,expect,it,vi} from "vitest";
import {randomUUID} from "node:crypto";
const state=vi.hoisted(()=>({user:{id:"",role:"SUPER_ADMIN",name:"x"} as {id:string;role:string;name:string}|null}));
vi.mock("next/navigation",()=>({redirect:(url:string)=>{throw new Error(`REDIRECT:${url}`)}}));
vi.mock("next/cache",()=>({revalidatePath:()=>{}}));
vi.mock("@/server/authz",()=>({isLocalDemo:()=>false,requireUser:async(roles?:string[])=>{if(!state.user)throw new Error("UNAUTH");if(roles&&!roles.includes(state.user.role))throw new Error("FORBIDDEN");return state.user},validatedSessionUser:async()=>state.user}));
const url=process.env.TEST_DATABASE_URL;
const enabled=Boolean(url&&/@(localhost|127\.0\.0\.1)[:/]/.test(url));
describe.skipIf(!enabled)("受付係の選定と受付専用の範囲（実DB・使い捨てテストDBのみ）",()=>{
  let db:typeof import("@/server/db").db;let svc:typeof import("@/features/reception/service");let acc:typeof import("@/features/reception/access");let act:typeof import("@/features/reception/actions");let events:typeof import("@/features/events/data");let checkin:typeof import("@/features/checkins/service");let tok:typeof import("@/features/tickets/token");let exportRoute:typeof import("@/app/api/exports/[kind]/route");let bookRoute:typeof import("@/app/api/ledger/books/csv/route");let staff:typeof import("@/features/staff/staff-service");
  const u:Record<string,{id:string;role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF";name:string}>={};const run=randomUUID().slice(0,6);let eventId="",otherEventId="",categoryId="",seq=0;
  const as=(k:string)=>{state.user=u[k]};
  async function thrown(fn:()=>Promise<unknown>){try{await fn();return "none"}catch(e){return e instanceof Error?e.message:String(e)}}
  async function mkEvent(managerId:string){const day=new Date(Date.now()+30*86400000);return (await db.event.create({data:{categoryId,name:`受付${++seq}-${run}`,description:"テスト用イベントです。",eventDate:day,startTime:day,receptionStartTime:day,endTime:new Date(day.getTime()+3600000),venueName:"会場",address:"住所",capacity:50,price:3000,organizer:"主催",managerId,applicationDeadline:day,cancellationPolicy:"返金不可",bankInformation:"",status:"PUBLISHED"}})).id}
  async function ticket(ev:string,name:string,o:{paid?:boolean;status?:"ACTIVE"|"CANCELLED"|"PROVISIONAL"}={}){
    const p=await db.participant.create({data:{name:`${name}-${run}`,nameKana:`カナ${name}`,phone:"090-1234-9999",email:`secret-${++seq}-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase()}});
    const id=randomUUID();await db.ticket.create({data:{id,eventId:ev,participantId:p.id,ticketNumber:`RC-${run}-${++seq}`,qrTokenHash:tok.hashTicketToken(tok.issueTicketToken(id,1,tok.qrTokenSecret())),status:o.status??(o.paid===false?"PROVISIONAL":"ACTIVE"),paymentStatus:o.status==="CANCELLED"?"CANCELLED":o.paid===false?"UNPAID":"PAID"}});
    await db.eventRegistration.create({data:{eventId:ev,participantId:p.id,ticketId:id,attendanceStatus:o.paid===false?"APPLIED":"PAID",applicationSource:"WEB"}});return {id,p};
  }
  beforeAll(async()=>{
    Object.assign(process.env,{DATABASE_URL:url,QR_TOKEN_SECRET:"y".repeat(48)});
    ({db}=await import("@/server/db"));svc=await import("@/features/reception/service");acc=await import("@/features/reception/access");act=await import("@/features/reception/actions");events=await import("@/features/events/data");checkin=await import("@/features/checkins/service");tok=await import("@/features/tickets/token");exportRoute=await import("@/app/api/exports/[kind]/route");bookRoute=await import("@/app/api/ledger/books/csv/route");staff=await import("@/features/staff/staff-service");
    const mk=async(key:string,role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF")=>{const x=await db.user.create({data:{name:`${key}-${run}`,email:`${key}-${run}@example.com`,role}});u[key]={id:x.id,role,name:x.name}};
    await Promise.all([mk("admin","SUPER_ADMIN"),mk("mgr","EVENT_MANAGER"),mk("mgr2","EVENT_MANAGER"),mk("r1","RECEPTION_STAFF"),mk("r2","RECEPTION_STAFF"),mk("r3","RECEPTION_STAFF"),mk("col","RECEPTION_STAFF"),mk("sus","RECEPTION_STAFF")]);
    await db.user.update({where:{id:u.sus.id},data:{status:"SUSPENDED"}});
    categoryId=(await db.eventCategory.create({data:{name:`RC-${run}`,slug:`rc-${randomUUID()}`}})).id;
    eventId=await mkEvent(u.mgr.id);otherEventId=await mkEvent(u.mgr2.id);
    await db.eventRoleAssignment.create({data:{eventId:otherEventId,userId:u.col.id,role:"COLLECTOR",assignedBy:u.admin.id}});
  });
  afterAll(async()=>{await db?.$disconnect()});

  it("受付係は2名以上で選ぶ。1名は不可・停止中や受付スタッフでない人は選べない・権限のない人は変更できない",async()=>{
    const set=(who:string,ids:string[],ev=eventId)=>svc.setReceptionists(u[who],{eventId:ev,userIds:ids});
    expect(await set("mgr",[u.r1.id])).toEqual({ok:false,error:"too_few"});
    expect(await set("mgr",[u.r1.id,u.r1.id])).toEqual({ok:false,error:"too_few"}); // 同じ人を2回は1名
    expect(await set("mgr",[u.r1.id,u.sus.id])).toEqual({ok:false,error:"bad_staff"});
    expect(await set("mgr",[u.r1.id,u.mgr2.id])).toEqual({ok:false,error:"bad_staff"});
    expect(await set("mgr2",[u.r1.id,u.r2.id])).toEqual({ok:false,error:"forbidden"});
    expect(await set("r3",[u.r1.id,u.r2.id])).toEqual({ok:false,error:"forbidden"});
    expect(await db.eventStaff.count({where:{eventId}})).toBe(0);
    expect(await set("mgr",[u.r1.id,u.r2.id])).toEqual({ok:true,count:2});
    expect((await svc.listReceptionCandidates(eventId)).filter(c=>c.assigned).map(c=>c.id).sort()).toEqual([u.r1.id,u.r2.id].sort());
    expect(await db.auditLog.count({where:{action:"EVENT_RECEPTION_ASSIGNED",entityId:eventId,actorId:u.mgr.id}})).toBe(1);
  });
  it("入れ替え・解除ができ、受付スタッフ以外の担当割当(ほかの役割の人)は変えない",async()=>{
    await db.eventStaff.create({data:{eventId,userId:u.mgr2.id}});
    expect(await svc.setReceptionists(u.admin,{eventId,userIds:[u.r2.id,u.r3.id]})).toEqual({ok:true,count:2});
    expect((await db.eventStaff.findMany({where:{eventId}})).map(s=>s.userId).sort()).toEqual([u.mgr2.id,u.r2.id,u.r3.id].sort());
    expect(await svc.setReceptionists(u.admin,{eventId,userIds:[]})).toEqual({ok:true,count:0});
    expect((await db.eventStaff.findMany({where:{eventId}})).map(s=>s.userId)).toEqual([u.mgr2.id]);
    await db.eventStaff.deleteMany({where:{eventId,userId:u.mgr2.id}});
    await svc.setReceptionists(u.admin,{eventId,userIds:[u.r1.id,u.r2.id]});
  });
  it("受付係に選ばれた人だけが、そのイベントを見られて受付できる。選ばれていない人はできない",async()=>{
    const t=await ticket(eventId,"受付対象");const token=tok.issueTicketToken(t.id,1,tok.qrTokenSecret());
    expect((await events.listEvents(u.r1)).map(e=>e.id)).toEqual([eventId]);
    expect((await events.listEvents(u.r3)).map(e=>e.id)).not.toContain(eventId);
    const no=await checkin.processCheckin({token,eventId,operatorId:u.r3.id,operatorName:u.r3.name,operatorRole:"RECEPTION_STAFF"});expect(no.kind).toBe("FORBIDDEN");
    const ok=await checkin.processCheckin({token,eventId,operatorId:u.r1.id,operatorName:u.r1.name,operatorRole:"RECEPTION_STAFF"});expect(ok.kind).toBe("OK");
  });
  it("参加者名簿(確認)は、受付係・イベント管理者・システム管理者が見られる。電話番号・メールは含まれず、取消は出ない",async()=>{
    await ticket(eventId,"未入金の人",{paid:false});await ticket(eventId,"取消の人",{status:"CANCELLED"});
    const v=(await svc.receptionRoster(u.r2,eventId))!;
    expect(v.total).toBe(2);expect(v.checkedIn).toBe(1);
    expect(v.rows.map(r=>r.name)).toEqual(expect.arrayContaining([`受付対象-${run}`,`未入金の人-${run}`]));
    expect(v.rows.some(r=>r.name.startsWith("取消の人"))).toBe(false);
    expect(JSON.stringify(v)).not.toContain("090-1234-9999");expect(JSON.stringify(v)).not.toContain("secret-");
    expect((await svc.receptionRoster(u.r2,eventId,"未入金"))!.rows).toHaveLength(1);
    expect(await svc.receptionRoster(u.r3,eventId)).toBeNull();
    expect(await svc.receptionRoster(u.mgr2,eventId)).toBeNull();
    expect(await svc.receptionRoster(u.mgr,eventId)).not.toBeNull();expect(await svc.receptionRoster(u.admin,eventId)).not.toBeNull();
  });
  it("受付だけの人は、受付以外の業務画面を開くと受付画面へ案内される。集金担当などの指定がある人・管理者は従来どおり",async()=>{
    expect(await acc.isReceptionOnly(u.r1)).toBe(true);expect(await acc.isReceptionOnly(u.col)).toBe(false);
    expect(await acc.isReceptionOnly(u.mgr)).toBe(false);expect(await acc.isReceptionOnly(u.admin)).toBe(false);
    as("r1");expect(await thrown(()=>acc.requireBackOffice(["SUPER_ADMIN","EVENT_MANAGER","RECEPTION_STAFF"]))).toBe("REDIRECT:/checkin");
    expect(await thrown(()=>acc.requireBackOffice())).toBe("REDIRECT:/checkin");
    as("col");expect((await acc.requireBackOffice(["RECEPTION_STAFF"])).id).toBe(u.col.id);
    as("mgr");expect((await acc.requireBackOffice(["EVENT_MANAGER"])).id).toBe(u.mgr.id);
    // 指定が外れる(無効)と、受付だけの扱いになる
    await db.eventRoleAssignment.updateMany({where:{userId:u.col.id},data:{active:false}});expect(await acc.isReceptionOnly(u.col)).toBe(true);
    await db.eventRoleAssignment.updateMany({where:{userId:u.col.id},data:{active:true}});
  });
  it("受付だけの人は、CSVの書き出しも拒否される",async()=>{
    as("r1");
    expect((await exportRoute.GET(new Request("http://x/api/exports/checkins"),{params:Promise.resolve({kind:"checkins"})})).status).toBe(403);
    expect((await bookRoute.GET(new Request("http://x/api/ledger/books/csv?year=2026"))).status).toBe(403);
    as("admin");expect((await exportRoute.GET(new Request("http://x/api/exports/checkins"),{params:Promise.resolve({kind:"checkins"})})).status).toBe(200);
  });
  it("画面のServer Action: 保存すると結果つきで戻る。1名はエラー。権限のない役割は拒否",async()=>{
    const f=(ids:string[])=>{const x=new FormData();x.set("eventId",eventId);for(const i of ids)x.append("userId",i);return x};
    as("mgr");
    expect(await thrown(()=>act.saveReceptionists(f([u.r1.id])))).toBe(`REDIRECT:/events/${eventId}/reception?error=too_few`);
    expect(await thrown(()=>act.saveReceptionists(f([u.r1.id,u.r2.id,u.r3.id])))).toBe(`REDIRECT:/events/${eventId}/reception?notice=saved&count=3`);
    as("r1");expect(await thrown(()=>act.saveReceptionists(f([])))).toBe("FORBIDDEN");
    expect(await db.eventStaff.count({where:{eventId}})).toBe(3);
  });
  it("削除済みにしたスタッフは、受付係の割当からも外れる",async()=>{
    await db.auditLog.create({data:{actorId:u.r3.id,action:"X_TEST",entityType:"T",entityId:"t"}});
    expect(await staff.deleteStaffAccount(u.admin,{userId:u.r3.id})).toEqual({ok:true,mode:"ARCHIVED"});
    expect(await db.eventStaff.count({where:{userId:u.r3.id}})).toBe(0);
  });
});
