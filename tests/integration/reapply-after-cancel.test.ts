import {afterAll,beforeAll,describe,expect,it,vi} from "vitest";
import {randomUUID} from "node:crypto";
const state=vi.hoisted(()=>({user:{id:"",role:"SUPER_ADMIN",name:"x"} as {id:string;role:string;name:string}|null}));
vi.mock("next/navigation",()=>({redirect:(url:string)=>{throw new Error(`REDIRECT:${url}`)}}));
vi.mock("next/cache",()=>({revalidatePath:()=>{}}));
vi.mock("@/server/authz",()=>({isLocalDemo:()=>false,requireUser:async(roles?:string[])=>{if(!state.user)throw new Error("UNAUTH");if(roles&&!roles.includes(state.user.role))throw new Error("FORBIDDEN");return state.user},validatedSessionUser:async()=>state.user}));
const url=process.env.TEST_DATABASE_URL;
const enabled=Boolean(url&&/@(localhost|127\.0\.0\.1)[:/]/.test(url));
const secret="r".repeat(48);
describe.skipIf(!enabled)("キャンセル後の再申込（実DB・使い捨てテストDBのみ）",()=>{
  let db:typeof import("@/server/db").db;let reg:typeof import("@/features/participants/actions");let self:typeof import("@/features/participants/self-service-actions");let tok:typeof import("@/features/participants/registration-token");let my:typeof import("@/features/participants/my-registration");let move:typeof import("@/features/transfers/move-registration");let adm:typeof import("@/features/admin-notify/domain");
  let mgrId="",categoryId="";const run=randomUUID().slice(0,6);let seq=0;
  const form=(o:Record<string,string|number>)=>{const f=new FormData();for(const [k,v] of Object.entries(o))f.set(k,String(v));return f};
  async function thrown(fn:()=>Promise<unknown>){try{await fn();return "none"}catch(e){return e instanceof Error?e.message:String(e)}}
  async function mkEvent(name:string,o:{capacity?:number;status?:"PUBLISHED"|"CLOSED";deadlineDays?:number}={}){
    const day=new Date(Date.now()+30*86400000);
    return (await db.event.create({data:{categoryId,name:`${name}-${run}`,description:"テスト用イベントです。",eventDate:day,startTime:day,receptionStartTime:day,endTime:new Date(day.getTime()+3600000),venueName:"会場",address:"住所",capacity:o.capacity??50,price:3000,organizer:"主催",managerId:mgrId,applicationDeadline:new Date(Date.now()+(o.deadlineDays??20)*86400000),cancellationPolicy:"返金不可",bankInformation:"",status:o.status??"PUBLISHED"}})).id;
  }
  /** 申込フォームと同じ処理で申し込む。同じ人(メール・電話)で何度でも申し込める。 */
  async function apply(eventId:string,who:{n:number},quantity=1){
    const r=await thrown(()=>reg.registerParticipant({},form({eventId,name:`再申込${who.n}-${run}`,nameKana:"サイモウシコミ",phone:`090${String(2e7+who.n*41+run.charCodeAt(0)*101).padStart(8,"0")}`,email:`re${who.n}-${run}@example.com`,quantity,privacy:"on"})));
    const m=r.match(/mine=([^&]+)/);if(!m)return {redirect:r,token:"",id:"",duplicate:false};
    const token=decodeURIComponent(m[1]);
    return {redirect:r,token,id:tok.verifyRegistrationToken(token,secret)!,duplicate:/duplicate=1/.test(r)};
  }
  const person=()=>({n:++seq});
  const regOf=(id:string)=>db.eventRegistration.findUniqueOrThrow({where:{id},include:{ticket:true,participant:true}});
  const cancel=(token:string)=>thrown(()=>self.cancelMyRegistration(form({token})));
  beforeAll(async()=>{
    Object.assign(process.env,{DATABASE_URL:url,QR_TOKEN_SECRET:secret});
    ({db}=await import("@/server/db"));reg=await import("@/features/participants/actions");self=await import("@/features/participants/self-service-actions");tok=await import("@/features/participants/registration-token");my=await import("@/features/participants/my-registration");move=await import("@/features/transfers/move-registration");adm=await import("@/features/admin-notify/domain");
    mgrId=(await db.user.create({data:{name:`mgr-${run}`,email:`mgr-${run}@example.com`,role:"EVENT_MANAGER"}})).id;
    categoryId=(await db.eventCategory.create({data:{name:`RA-${run}`,slug:`ra-${randomUUID()}`}})).id;
  });
  afterAll(async()=>{await db?.$disconnect()});

  it("キャンセルしたあと、同じメール・電話で申し込み直せる。登録は1件のまま有効に戻り、新しいチケットが発行される(以前の取消済みチケットは残る)",async()=>{
    const ev=await mkEvent("再申込");const p=person();
    const first=await apply(ev,p);expect(first.id).not.toBe("");
    const oldTicketId=(await regOf(first.id)).ticketId!;
    expect(await cancel(first.token)).toContain("notice=cancelled");
    // これまでは、ここで「すでに申込済み」になり再申込できなかった
    const again=await apply(ev,p);
    expect(again.duplicate).toBe(false);expect(again.id).toBe(first.id);expect(again.token).toBe(first.token); // 同じ登録・同じマイページのURL
    const r=await regOf(first.id);
    expect(r).toMatchObject({attendanceStatus:"APPLIED",applicationSource:"WEB"});
    expect(r.ticketId).not.toBe(oldTicketId);expect(r.ticket).toMatchObject({status:"PROVISIONAL",paymentStatus:"UNPAID",claimed:true,participantId:r.participantId});
    expect(await db.eventRegistration.count({where:{eventId:ev,participantId:r.participantId}})).toBe(1);
    expect(await db.participant.count({where:{email:`re${p.n}-${run}@example.com`}})).toBe(1);
    expect(await db.ticket.findUniqueOrThrow({where:{id:oldTicketId}})).toMatchObject({status:"CANCELLED"});
    expect(await db.emailLog.count({where:{ticketId:r.ticketId!,kind:"REGISTRATION_COMPLETE"}})).toBe(1); // 新しいチケットの申込完了メール
    const [log]=await db.auditLog.findMany({where:{action:"PUBLIC_REGISTRATION_REAPPLIED",entityId:first.id}});
    expect(log.before).toMatchObject({attendanceStatus:"CANCELLED",ticketId:oldTicketId});expect(log.after).toMatchObject({participantId:r.participantId});
  });
  it("申し込み直しのときに、枚数を変えられる(1枚→3枚)。購入分は新しく作られ、古い購入分とは別。マイページは新しい購入分を表示する",async()=>{
    const ev=await mkEvent("枚数変更");const p=person();
    const first=await apply(ev,p,2);const oldOrderId=(await regOf(first.id)).ticket!.orderId!;
    await cancel(first.token);
    const again=await apply(ev,p,3);expect(again.duplicate).toBe(false);
    const r=await regOf(first.id);expect(r.ticket!.orderId).not.toBe(oldOrderId);
    const order=await db.ticketOrder.findUniqueOrThrow({where:{id:r.ticket!.orderId!}});expect(order).toMatchObject({quantity:3,claimedCount:1,buyerParticipantId:r.participantId});
    expect(await db.ticket.count({where:{orderId:order.id,status:{notIn:["CANCELLED","EXPIRED"]}}})).toBe(3);
    const view=await my.getMyRegistration(again.token);
    expect(view).toMatchObject({attendanceStatus:"APPLIED",canReapply:false,order:{quantity:3,claimedCount:1},quantity:{summary:{active:3,claimedActive:1,unclaimed:2}}});
    // 古い購入分の取消済みチケットは、有効な枚数に数えない
    expect(await db.ticket.count({where:{orderId:oldOrderId,status:{notIn:["CANCELLED","EXPIRED"]}}})).toBe(0);
  });
  it("まとめ買いをキャンセルして、1枚で申し込み直すと、マイページに古い購入分(友人が持つチケットなど)は出ない",async()=>{
    const ev=await mkEvent("1枚で再申込");const p=person();
    const first=await apply(ev,p,2);const r1=await regOf(first.id);
    const spare=(await db.ticket.findMany({where:{orderId:r1.ticket!.orderId!,claimed:false}}))[0];
    const friend=await db.participant.create({data:{name:`友人-${run}-${p.n}`,nameKana:"ユウジン",phone:`080${String(3e7+p.n).padStart(8,"0")}`,email:`fr${p.n}-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase()}});
    await db.ticket.update({where:{id:spare.id},data:{claimed:true,participantId:friend.id,status:"ACTIVE"}}); // 友人が受け取り済みの1枚
    await cancel(first.token);
    const again=await apply(ev,p,1);expect(again.duplicate).toBe(false);
    const view=(await my.getMyRegistration(again.token))!;
    expect(view.order).toBeNull();
    expect(view.quantity).toMatchObject({summary:{active:1,claimedActive:1,unclaimed:0}});
    expect(view.tickets.map(t=>t.id)).toEqual([(await regOf(first.id)).ticketId]); // 表示されるのは、いまの自分のチケットだけ
    expect(await db.ticket.findUniqueOrThrow({where:{id:spare.id}})).toMatchObject({status:"ACTIVE",participantId:friend.id}); // 友人のチケットはそのまま
  });
  it("キャンセルと申し込み直しは何度でも繰り返せる。有効な登録は常に1件",async()=>{
    const ev=await mkEvent("繰り返し");const p=person();
    const a=await apply(ev,p);
    for(let i=0;i<3;i++){expect(await cancel(a.token)).toContain("notice=cancelled");const b=await apply(ev,p);expect(b.duplicate).toBe(false);expect((await regOf(a.id)).attendanceStatus).toBe("APPLIED")}
    expect(await db.ticket.count({where:{eventId:ev,participantId:(await regOf(a.id)).participantId,status:{notIn:["CANCELLED","EXPIRED"]}}})).toBe(1);
    expect(await db.ticket.count({where:{eventId:ev,participantId:(await regOf(a.id)).participantId,status:"CANCELLED"}})).toBe(3);
  });
  it("キャンセルしていない人の2回目の申込は、従来どおり「申込済み」(新しいチケットは作られない)",async()=>{
    const ev=await mkEvent("二重");const p=person();const a=await apply(ev,p);const before=await db.ticket.count({where:{eventId:ev}});
    const b=await apply(ev,p,3);
    expect(b.duplicate).toBe(true);expect(b.id).toBe(a.id);expect(await db.ticket.count({where:{eventId:ev}})).toBe(before);
    expect(await db.auditLog.count({where:{action:"PUBLIC_REGISTRATION_REAPPLIED",entityId:a.id}})).toBe(0);
  });
  it("満席なら再申込もできず、登録はキャンセルのまま。キャンセルで空いた席は、他の人が申し込める",async()=>{
    const ev=await mkEvent("満席",{capacity:1});const p=person(),q=person();
    const a=await apply(ev,p);
    expect(await apply(ev,q).then(x=>x.redirect)).not.toContain("mine=");           // 満席
    await cancel(a.token);
    const b=await apply(ev,q);expect(b.id).not.toBe("");                              // 空いた席に別の人が申し込む
    const c=await apply(ev,p);expect(c.id).toBe("");                                  // 元の人は満席で申し込めない
    expect((await regOf(a.id)).attendanceStatus).toBe("CANCELLED");
  });
  it("マイページの「もう一度申し込む」は、キャンセル済みで、申込受付中のときだけ出る",async()=>{
    const ev=await mkEvent("案内");const a=await apply(ev,person());
    expect((await my.getMyRegistration(a.token))!.canReapply).toBe(false);
    await cancel(a.token);
    expect((await my.getMyRegistration(a.token))!.canReapply).toBe(true);
    await db.event.update({where:{id:ev},data:{status:"CLOSED"}});expect((await my.getMyRegistration(a.token))!.canReapply).toBe(false);
    await db.event.update({where:{id:ev},data:{status:"PUBLISHED",applicationDeadline:new Date(Date.now()-3600000)}});expect((await my.getMyRegistration(a.token))!.canReapply).toBe(false);
  });
  it("キャンセル済みの人が、譲渡・配布でチケットを受け取れる(これまでは「すでに登録済み」で失敗した)。有効な登録がある人には従来どおり断る",async()=>{
    const ev=await mkEvent("受け取り");const p=person();const a=await apply(ev,p);await cancel(a.token);
    const regC=await regOf(a.id);expect(regC.ticketId).not.toBeNull(); // 本人キャンセルでは古いチケットとの結びつきが残る
    const giver=await apply(ev,person(),2);const gv=await regOf(giver.id);
    const spare=(await db.ticket.findMany({where:{orderId:gv.ticket!.orderId!,claimed:false}}))[0];
    await db.ticket.update({where:{id:spare.id},data:{claimed:true,participantId:regC.participantId}});
    const moved=await db.$transaction(tx=>move.moveRegistration(tx,{ticketId:spare.id,eventId:ev,toParticipantId:regC.participantId,orderClaim:true}));
    expect(moved.id).toBe(a.id);expect(await regOf(a.id)).toMatchObject({ticketId:spare.id,attendanceStatus:"APPLIED"});
    // すでに有効な登録がある人へは受け渡せない
    const spare2=(await db.ticket.findMany({where:{orderId:gv.ticket!.orderId!,claimed:false}}));
    expect(spare2).toHaveLength(0);
    const other=await apply(ev,person(),2);const ov=await regOf(other.id);const sp=(await db.ticket.findMany({where:{orderId:ov.ticket!.orderId!,claimed:false}}))[0];
    expect(await thrown(()=>db.$transaction(tx=>move.moveRegistration(tx,{ticketId:sp.id,eventId:ev,toParticipantId:regC.participantId,orderClaim:true})))).toContain("ALREADY_REGISTERED");
  });
  it("管理者への新規申込通知: 再申込のときだけ鍵が変わり、同じ登録でも通知される。通常の鍵は従来どおり",()=>{
    expect(adm.dedupeKey("reg1","user1","LINE")).toBe("ADMIN_REG:reg1:user1:LINE");
    expect(adm.dedupeKey("reg1","user1","LINE","tkt9")).toBe("ADMIN_REG:reg1:tkt9:user1:LINE");
    expect(adm.dedupeKey("reg1","user1","LINE","tkt9")).not.toBe(adm.dedupeKey("reg1","user1","LINE"));
  });
});
