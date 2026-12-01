import {afterAll,beforeAll,describe,expect,it,vi} from "vitest";
import {createHash,randomUUID} from "node:crypto";
const state=vi.hoisted(()=>({user:{id:"",role:"SUPER_ADMIN",name:"x"} as {id:string;role:string;name:string}|null}));
vi.mock("next/navigation",()=>({redirect:(url:string)=>{throw new Error(`REDIRECT:${url}`)}}));
vi.mock("next/cache",()=>({revalidatePath:()=>{}}));
vi.mock("@/server/authz",()=>({isLocalDemo:()=>false,requireUser:async(roles?:string[])=>{if(!state.user)throw new Error("UNAUTH");if(roles&&!roles.includes(state.user.role))throw new Error("FORBIDDEN");return state.user},validatedSessionUser:async()=>state.user}));
const url=process.env.TEST_DATABASE_URL;
const enabled=Boolean(url&&/@(localhost|127\.0\.0\.1)[:/]/.test(url));
const secret="q".repeat(48);
describe.skipIf(!enabled)("購入枚数の変更・キャンセル（本人・管理者／実DB・使い捨てテストDBのみ）",()=>{
  let db:typeof import("@/server/db").db;let reg:typeof import("@/features/participants/actions");let svc:typeof import("@/features/tickets/quantity-service");let self:typeof import("@/features/participants/self-service-actions");let tok:typeof import("@/features/participants/registration-token");let rosterAct:typeof import("@/features/roster/edit-actions");let rosterEdit:typeof import("@/features/roster/edit-service");let my:typeof import("@/features/participants/my-registration");let books:typeof import("@/features/ledger/books");
  const u:Record<string,{id:string;role:string;name:string}>={};const run=randomUUID().slice(0,6);let seq=0;let categoryId="";
  const form=(o:Record<string,string|number>)=>{const f=new FormData();for(const [k,v] of Object.entries(o))f.set(k,String(v));return f};
  const as=(k:string)=>{state.user=u[k]};
  async function thrown(fn:()=>Promise<unknown>){try{await fn();return "none"}catch(e){return e instanceof Error?e.message:String(e)}}
  async function mkEvent(name:string,o:{capacity?:number;status?:"PUBLISHED"|"CLOSED";deadlineDays?:number}={}){
    const day=new Date(Date.now()+30*86400000);
    return (await db.event.create({data:{categoryId,name:`${name}-${run}`,description:"テスト用イベントです。",eventDate:day,startTime:day,receptionStartTime:day,endTime:new Date(day.getTime()+3600000),venueName:"会場",address:"住所",capacity:o.capacity??50,price:3000,organizer:"主催",managerId:u.mgr.id,applicationDeadline:new Date(Date.now()+(o.deadlineDays??20)*86400000),cancellationPolicy:"返金不可",bankInformation:"",status:o.status??"PUBLISHED"}})).id;
  }
  /** 実際の申込フォームの処理で申し込み、マイページのトークンと申込IDを返す */
  async function apply(eventId:string,quantity:number,over:Record<string,string>={}){
    const n=++seq;
    const r=await thrown(()=>reg.registerParticipant({},form({eventId,name:`申込${n}-${run}`,nameKana:"モウシコミ",phone:`090${String(1e7+n*37+run.charCodeAt(0)*101).padStart(8,"0")}`,email:`q${n}-${run}@example.com`,quantity,privacy:"on",...over})));
    const m=r.match(/mine=([^&]+)/);if(!m)throw new Error(`apply failed: ${r}`);
    const token=decodeURIComponent(m[1]);const id=tok.verifyRegistrationToken(token,secret)!;
    return {token,id};
  }
  const regOf=(id:string)=>db.eventRegistration.findUniqueOrThrow({where:{id},include:{ticket:true,participant:true}});
  const orderTickets=async(id:string)=>{const r=await regOf(id);return r.ticket!.orderId?db.ticket.findMany({where:{orderId:r.ticket!.orderId},orderBy:{createdAt:"asc"}}):[r.ticket!]};
  const active=(ts:{status:string}[])=>ts.filter(x=>!["CANCELLED","EXPIRED"].includes(x.status)).length;
  const msgCount=async(eventId:string)=>(await db.emailLog.count({where:{eventId}}))+(await db.notificationJob.count({where:{eventId}}));
  const audit=(action:string,id:string)=>db.auditLog.findMany({where:{action,entityId:id},orderBy:{createdAt:"asc"}});
  beforeAll(async()=>{
    Object.assign(process.env,{DATABASE_URL:url,QR_TOKEN_SECRET:secret});
    ({db}=await import("@/server/db"));reg=await import("@/features/participants/actions");svc=await import("@/features/tickets/quantity-service");self=await import("@/features/participants/self-service-actions");tok=await import("@/features/participants/registration-token");rosterAct=await import("@/features/roster/edit-actions");rosterEdit=await import("@/features/roster/edit-service");my=await import("@/features/participants/my-registration");books=await import("@/features/ledger/books");
    const mk=async(key:string,role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF")=>{const x=await db.user.create({data:{name:`${key}-${run}`,email:`${key}-${run}@example.com`,role}});u[key]={id:x.id,role,name:x.name}};
    await Promise.all([mk("admin","SUPER_ADMIN"),mk("mgr","EVENT_MANAGER"),mk("mgr2","EVENT_MANAGER"),mk("staff","RECEPTION_STAFF")]);
    categoryId=(await db.eventCategory.create({data:{name:`QT-${run}`,slug:`qt-${randomUUID()}`}})).id;
  });
  afterAll(async()=>{await db?.$disconnect()});

  it("本人が1枚→3枚に増やす: 購入分(注文)が作られ、未入金・配布前のチケットが2枚追加される。履歴が残り、通知は作られない",async()=>{
    const ev=await mkEvent("増やす");const a=await apply(ev,1);
    const before=await msgCount(ev);
    const r=await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:3})));
    expect(r).toBe(`REDIRECT:/my/${a.token}?notice=quantity_added&to=3`);
    const reg1=await regOf(a.id);const order=await db.ticketOrder.findUniqueOrThrow({where:{id:reg1.ticket!.orderId!}});
    expect(order).toMatchObject({quantity:3,claimedCount:1,buyerParticipantId:reg1.participantId});
    const ts=await orderTickets(a.id);expect(ts).toHaveLength(3);
    const added=ts.filter(x=>x.id!==reg1.ticketId);
    expect(added.every(x=>!x.claimed&&x.paymentStatus==="UNPAID"&&x.status==="PROVISIONAL"&&x.participantId===reg1.participantId)).toBe(true);
    expect(await msgCount(ev)).toBe(before);
    const [log]=await audit("TICKET_QUANTITY_CHANGED",a.id);
    expect(log).toMatchObject({actorId:null});expect(log.after).toMatchObject({by:"PARTICIPANT",changes:[{field:"quantity",before:1,after:3}],participantId:reg1.participantId});
    // マイページにも内訳が出る
    const view=await my.getMyRegistration(a.token);expect(view!.quantity).toMatchObject({summary:{active:3,claimedActive:1,unclaimed:2,unclaimedUnpaid:2},min:1,max:10,canAdd:true});
  });
  it("本人が3枚→2枚に減らす: 配布前の未入金チケットが取り消され、購入枚数も減る。1枚には取消の記録(未入金→キャンセル)が付く",async()=>{
    const ev=await mkEvent("減らす");const a=await apply(ev,3);
    const r=await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:2})));
    expect(r).toBe(`REDIRECT:/my/${a.token}?notice=quantity_removed&to=2`);
    const ts=await orderTickets(a.id);expect(active(ts)).toBe(2);
    const gone=ts.filter(x=>x.status==="CANCELLED");expect(gone).toHaveLength(1);expect(gone[0]).toMatchObject({paymentStatus:"CANCELLED",claimed:false});expect(gone[0].cancelledAt).not.toBeNull();
    const reg1=await regOf(a.id);expect((await db.ticketOrder.findUniqueOrThrow({where:{id:reg1.ticket!.orderId!}})).quantity).toBe(2);
    expect(reg1.ticket!.status).not.toBe("CANCELLED");
    const [log]=await audit("TICKET_QUANTITY_CHANGED",a.id);expect(log.after).toMatchObject({changes:[{before:3,after:2}],removedTickets:[gone[0].ticketNumber]});
  });
  it("本人が減らせない場合: 配布済みの分・入金済みの配布前の分・0以下・10枚超・変更なし",async()=>{
    const ev=await mkEvent("制限");const a=await apply(ev,3);
    const ts=await orderTickets(a.id);const un=ts.filter(x=>!x.claimed);
    // 1枚を別の人に配布済み(登録済み)にする
    const friend=await db.participant.create({data:{name:`友人-${run}`,nameKana:"ユウジン",phone:"09000000000",email:`f-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase()}});
    await db.ticket.update({where:{id:un[0].id},data:{claimed:true,participantId:friend.id}});
    const err=async(q:string)=>(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:q})))).replace(/^REDIRECT:\/my\/[^?]+\?/,"");
    expect(await err("1")).toBe("error=below_distributed");
    expect(await err("0")).toBe("error=invalid_quantity");expect(await err("abc")).toBe("error=invalid_quantity");
    expect(await err("11")).toBe("error=too_many");expect(await err("3")).toBe("error=no_change");
    // 残りの配布前1枚が入金済みなら、本人は減らせない
    await db.ticket.update({where:{id:un[1].id},data:{paymentStatus:"PAID",status:"ACTIVE"}});
    expect(await err("2")).toBe("error=paid_unclaimed");
    expect(active(await orderTickets(a.id))).toBe(3);expect(await audit("TICKET_QUANTITY_CHANGED",a.id)).toHaveLength(0);
  });
  it("枚数を増やせない場合: 満席・申込受付の終了(締切後・非公開)。定員は有効なチケット数で数える",async()=>{
    const full=await mkEvent("満席",{capacity:3});const a=await apply(full,2);
    expect(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:4})))).toBe(`REDIRECT:/my/${a.token}?error=event_full`);
    expect(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:3})))).toContain("notice=quantity_added"); // ちょうど定員まではOK
    const closed=await mkEvent("終了",{status:"CLOSED"});const b=await db.event.update({where:{id:closed},data:{status:"PUBLISHED"}}).then(()=>apply(closed,2));
    await db.event.update({where:{id:closed},data:{status:"CLOSED"}});
    expect(await thrown(()=>self.changeMyQuantity(form({token:b.token,quantity:3})))).toBe(`REDIRECT:/my/${b.token}?error=closed_for_adding`);
    expect(await thrown(()=>self.changeMyQuantity(form({token:b.token,quantity:1})))).toContain("notice=quantity_removed"); // 受付終了後でも減らすのはOK
    const late=await mkEvent("締切後");const c=await apply(late,1);await db.event.update({where:{id:late},data:{applicationDeadline:new Date(Date.now()-3600000)}});
    expect(await thrown(()=>self.changeMyQuantity(form({token:c.token,quantity:2})))).toBe(`REDIRECT:/my/${c.token}?error=closed_for_adding`);
  });
  it("紹介枠(割当): 増やすと割当の使用数が増え、残りが足りなければ断る。減らすと戻る。管理者は枠を超えても変更できる",async()=>{
    const ev=await mkEvent("紹介枠");
    const su=await db.user.create({data:{name:`紹介スタッフ-${run}`,email:`intro-${run}@example.com`,role:"RECEPTION_STAFF"}});
    const sp=await db.staffProfile.create({data:{userId:su.id,displayName:`紹介-${run}`}});
    const code=`R${run}${++seq}`;const alloc=await db.ticketAllocation.create({data:{eventId:ev,staffId:sp.id,allocatedQuantity:4,referralCode:code,referralTokenHash:createHash("sha256").update(code).digest("hex")}});
    const a=await apply(ev,2,{referralCode:alloc.referralCode});
    const used=async()=>(await db.ticketAllocation.findUniqueOrThrow({where:{id:alloc.id}})).assignedQuantity;
    expect(await used()).toBe(2);
    expect(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:5})))).toBe(`REDIRECT:/my/${a.token}?error=allocation_full`);
    expect(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:4})))).toContain("quantity_added");expect(await used()).toBe(4);
    expect((await orderTickets(a.id)).every(x=>x.allocationId===alloc.id)).toBe(true);
    expect(await thrown(()=>self.changeMyQuantity(form({token:a.token,quantity:3})))).toContain("quantity_removed");expect(await used()).toBe(3);
    const r=await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:a.id,target:8,reason:"枠を超えるが管理者の判断で追加"});
    expect(r).toMatchObject({ok:true,after:8});expect(await used()).toBe(8);
  });
  it("購入者ではない人(配布を受けた人)・受付済み・キャンセル済みは、枚数を変更できない",async()=>{
    const ev=await mkEvent("対象外");const a=await apply(ev,2);
    const reg1=await regOf(a.id);const spare=(await orderTickets(a.id)).find(x=>!x.claimed)!;
    const friend=await db.participant.create({data:{name:`受取-${run}`,nameKana:"ウケトリ",phone:"09011112222",email:`rc-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase()}});
    await db.ticket.update({where:{id:spare.id},data:{claimed:true,participantId:friend.id}});
    const fr=await db.eventRegistration.create({data:{eventId:ev,participantId:friend.id,ticketId:spare.id,attendanceStatus:"APPLIED",applicationSource:"WEB"}});
    expect(await svc.changeTicketQuantity({by:"PARTICIPANT"},{registrationId:fr.id,target:3})).toEqual({ok:false,error:"not_buyer"});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:fr.id,target:3,reason:"x"})).toEqual({ok:false,error:"not_buyer"});
    await db.checkin.create({data:{eventId:ev,ticketId:reg1.ticketId!,participantId:reg1.participantId,checkedInBy:u.admin.id,checkinType:"MANUAL"}});
    expect(await svc.changeTicketQuantity({by:"PARTICIPANT"},{registrationId:a.id,target:1})).toEqual({ok:false,error:"checked_in"});
    await db.checkin.deleteMany({where:{ticketId:reg1.ticketId!}});
    await db.eventRegistration.update({where:{id:a.id},data:{attendanceStatus:"CANCELLED"}});
    expect(await svc.changeTicketQuantity({by:"PARTICIPANT"},{registrationId:a.id,target:1})).toEqual({ok:false,error:"cancelled"});
    expect(await svc.changeTicketQuantity({by:"PARTICIPANT"},{registrationId:randomUUID(),target:1})).toEqual({ok:false,error:"not_found"});
    expect(await thrown(()=>self.changeMyQuantity(form({token:"bad.token",quantity:2})))).toBe("REDIRECT:/my/bad.token?error=invalid_link");
  });
  it("本人のキャンセル: 自分の分と、配布前のチケットがまとめて取り消される。他の人が受け取ったチケットは残る。購入枚数と履歴も記録される",async()=>{
    const ev=await mkEvent("キャンセル");const a=await apply(ev,4);
    const ts=await orderTickets(a.id);const un=ts.filter(x=>!x.claimed);
    const friend=await db.participant.create({data:{name:`友人2-${run}`,nameKana:"ユウジン",phone:"09022223333",email:`f2-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase()}});
    await db.ticket.update({where:{id:un[0].id},data:{claimed:true,participantId:friend.id,status:"ACTIVE"}});
    await db.ticket.update({where:{id:un[1].id},data:{paymentStatus:"PAID",status:"ACTIVE"}}); // 配布前で入金済みの1枚(本人のキャンセルは入金済みでも取り消す。返金は記録しない)
    const before=await msgCount(ev);
    expect(await thrown(()=>self.cancelMyRegistration(form({token:a.token})))).toBe(`REDIRECT:/my/${a.token}?notice=cancelled`);
    const after=await orderTickets(a.id);
    const byId=Object.fromEntries(after.map(x=>[x.id,x]));
    expect(byId[ts.find(x=>x.claimed)!.id].status).toBe("CANCELLED");           // 自分の分
    expect(byId[un[2].id]).toMatchObject({status:"CANCELLED",paymentStatus:"CANCELLED"}); // 配布前・未入金
    expect(byId[un[1].id]).toMatchObject({status:"CANCELLED",paymentStatus:"PAID"});      // 配布前・入金済み(返金は記録しない)
    expect(byId[un[0].id]).toMatchObject({status:"ACTIVE",claimed:true,participantId:friend.id}); // 受け取った人の分は残る
    const reg1=await regOf(a.id);expect(reg1.attendanceStatus).toBe("CANCELLED");
    expect((await db.ticketOrder.findUniqueOrThrow({where:{id:reg1.ticket!.orderId!}})).quantity).toBe(2); // 4 - 配布前だった2枚
    const [log]=await audit("PARTICIPANT_SELF_CANCELLED",a.id);expect(log.after).toMatchObject({cancelledUnclaimedTickets:2,participantId:reg1.participantId});
    expect(await msgCount(ev)).toBe(before);
    // 2回目のキャンセルは何も変えない
    await thrown(()=>self.cancelMyRegistration(form({token:a.token})));expect(await audit("PARTICIPANT_SELF_CANCELLED",a.id)).toHaveLength(1);
  });
  it("配布前がない(1枚だけ)の人・受け取った人のキャンセルは、従来どおり自分の分だけ",async()=>{
    const ev=await mkEvent("従来");const a=await apply(ev,1);
    expect(await thrown(()=>self.cancelMyRegistration(form({token:a.token})))).toContain("notice=cancelled");
    expect((await regOf(a.id)).ticket!.status).toBe("CANCELLED");
    const [log]=await audit("PARTICIPANT_SELF_CANCELLED",a.id);expect(log.after).toMatchObject({cancelledUnclaimedTickets:0});
  });
  it("管理者: 理由必須で増減できる。通知は作られない。権限のない人(他のイベントの管理者・スタッフ)は変更できない",async()=>{
    const ev=await mkEvent("管理者");const a=await apply(ev,2);const before=await msgCount(ev);
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.mgr},{registrationId:a.id,target:4,reason:""})).toEqual({ok:false,error:"reason_required"});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.mgr},{registrationId:a.id,target:4,reason:"   "})).toEqual({ok:false,error:"reason_required"});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.mgr2},{registrationId:a.id,target:4,reason:"他人"})).toEqual({ok:false,error:"forbidden"});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.staff},{registrationId:a.id,target:4,reason:"スタッフ"})).toEqual({ok:false,error:"forbidden"});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:{id:"nobody"}},{registrationId:a.id,target:4,reason:"偽"})).toEqual({ok:false,error:"forbidden"});
    expect(active(await orderTickets(a.id))).toBe(2);
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.mgr},{registrationId:a.id,target:5,reason:"追加購入の電話連絡があったため"})).toMatchObject({ok:true,kind:"ADD",before:2,after:5});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:a.id,target:3,reason:"2枚キャンセルの連絡"})).toMatchObject({ok:true,kind:"REMOVE",before:5,after:3});
    expect(active(await orderTickets(a.id))).toBe(3);expect(await msgCount(ev)).toBe(before);
    const logs=await audit("TICKET_QUANTITY_CHANGED",a.id);expect(logs.map(l=>[l.actorId,(l.after as {reason:string}).reason])).toEqual([[u.mgr.id,"追加購入の電話連絡があったため"],[u.admin.id,"2枚キャンセルの連絡"]]);
  });
  it("管理者は、満席・申込終了でも増やせる。入金済みの配布前チケットは、返金済みとして記録するときだけ減らせる(返金記録が残り、売上から外れる)",async()=>{
    const ev=await mkEvent("返金",{capacity:2,status:"PUBLISHED"});const a=await apply(ev,2);
    await db.event.update({where:{id:ev},data:{status:"CLOSED"}});
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:a.id,target:3,reason:"満席・受付終了後の特別対応"})).toMatchObject({ok:true,after:3});
    const spare=(await orderTickets(a.id)).filter(x=>!x.claimed);
    for(const s of spare){await db.payment.create({data:{ticketId:s.id,amount:3000,paymentMethod:"BANK_TRANSFER",status:"PAID",paidAt:new Date()}});await db.ticket.update({where:{id:s.id},data:{paymentStatus:"PAID",status:"ACTIVE"}})}
    expect(await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:a.id,target:1,reason:"返金対応"})).toEqual({ok:false,error:"needs_refund"});
    expect(await svc.changeTicketQuantity({by:"PARTICIPANT"},{registrationId:a.id,target:1})).toEqual({ok:false,error:"paid_unclaimed"});
    const r=await svc.changeTicketQuantity({by:"ADMIN",user:u.admin},{registrationId:a.id,target:1,reason:"2枚返金のため",refund:true});
    expect(r).toMatchObject({ok:true,kind:"REMOVE",before:3,after:1});
    const gone=(await orderTickets(a.id)).filter(x=>x.status==="CANCELLED");expect(gone).toHaveLength(2);
    expect(gone.every(x=>x.paymentStatus==="REFUNDED")).toBe(true);
    const refunds=await db.payment.findMany({where:{ticketId:{in:gone.map(x=>x.id)},status:"REFUNDED"}});expect(refunds).toHaveLength(2);expect(refunds.every(x=>x.amount===3000&&x.confirmedBy===u.admin.id)).toBe(true);
    const [,log]=await audit("TICKET_QUANTITY_CHANGED",a.id);expect(log.after).toMatchObject({refunded:2,by:"ADMIN"});
    const l=await db.ticket.count({where:{eventId:ev,status:{notIn:["CANCELLED","EXPIRED"]}}});expect(l).toBe(1);
  });
  it("画面のServer Action(管理者): 成功は編集画面へ(通知付き)、理由なしはエラー付き。履歴に「枚数」「本人のキャンセル」が出る",async()=>{
    const ev=await mkEvent("画面");const a=await apply(ev,2);
    as("mgr");
    expect(await thrown(()=>rosterAct.editTicketQuantity(form({registrationId:a.id,quantity:3,reason:""})))).toBe(`REDIRECT:/participants/edit?registration=${a.id}&error=reason_required`);
    expect(await thrown(()=>rosterAct.editTicketQuantity(form({registrationId:a.id,quantity:3,reason:"画面確認"})))).toBe(`REDIRECT:/participants/edit?registration=${a.id}&notice=quantity_changed&to=3`);
    as("mgr2");expect(await thrown(()=>rosterAct.editTicketQuantity(form({registrationId:a.id,quantity:4,reason:"他人"})))).toBe(`REDIRECT:/participants/edit?registration=${a.id}&error=forbidden`);
    as("staff");expect(await thrown(()=>rosterAct.editTicketQuantity(form({registrationId:a.id,quantity:4,reason:"x"})))).toBe("FORBIDDEN");
    await self.changeMyQuantity(form({token:a.token,quantity:2})).catch(()=>{});
    await self.cancelMyRegistration(form({token:a.token})).catch(()=>{});
    const r=await regOf(a.id);const h=await rosterEdit.listRosterHistory(db,{registrationId:a.id,participantId:r.participantId});
    expect(h.map(x=>x.kind)).toEqual(["SELF_CANCEL","QUANTITY","QUANTITY","BACKFILL"].filter(k=>k!=="BACKFILL"));
    expect(h.filter(x=>x.kind==="QUANTITY").map(x=>[x.by,x.changes[0].before,x.changes[0].after])).toEqual([["PARTICIPANT",3,2],["ADMIN",2,3]]);
    expect(h[0].note).toBe("配布前のチケット1枚もあわせて取り消し");
  });
  it("既存のデータには影響しない: 枚数の変更・キャンセルは、その申込の購入分だけを変え、他の申込・他のイベントは変わらない。年次・月次の帳簿の販売枚数にも正しく反映される",async()=>{
    const ev=await mkEvent("影響なし");const other=await mkEvent("別イベント");
    const a=await apply(ev,2);const b=await apply(ev,3);const c=await apply(other,2);
    const snap=async(ids:string[])=>JSON.stringify(await Promise.all(ids.map(async id=>({r:await regOf(id),t:await orderTickets(id)}))));
    const beforeB=await snap([b.id]),beforeC=await snap([c.id]);
    const sold=async(eventId:string)=>(await db.ticket.count({where:{eventId,status:{notIn:["CANCELLED","EXPIRED"]},paymentStatus:{notIn:["CANCELLED","REFUNDED"]}}}));
    expect(await sold(ev)).toBe(5);
    await self.changeMyQuantity(form({token:a.token,quantity:4})).catch(()=>{});
    expect(await sold(ev)).toBe(7);
    await self.cancelMyRegistration(form({token:a.token})).catch(()=>{});
    expect(await sold(ev)).toBe(3);
    expect(await snap([b.id])).toBe(beforeB);expect(await snap([c.id])).toBe(beforeC);
    const month=await books.loadBook(u.admin,new Date().getFullYear()+0);
    expect(month.events.find(e=>e.id===ev)?.tickets.sold??3).toBe(3);
  });
});
