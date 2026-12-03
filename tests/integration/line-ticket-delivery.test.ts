import {afterAll,beforeAll,beforeEach,describe,expect,it,vi} from "vitest";
import {createHmac,randomUUID} from "node:crypto";
const state=vi.hoisted(()=>({user:{id:"",role:"SUPER_ADMIN",name:"x"} as {id:string;role:string;name:string}|null,after:[] as (()=>unknown)[]}));
vi.mock("next/navigation",()=>({redirect:(url:string)=>{throw new Error(`REDIRECT:${url}`)}}));
vi.mock("next/cache",()=>({revalidatePath:()=>{}}));
vi.mock("next/server",async(orig)=>({...(await orig<typeof import("next/server")>()),after:(fn:()=>unknown)=>{state.after.push(fn)}}));
vi.mock("@/server/authz",()=>({isLocalDemo:()=>false,requireUser:async(roles?:string[])=>{if(!state.user)throw new Error("UNAUTH");if(roles&&!roles.includes(state.user.role))throw new Error("FORBIDDEN");return state.user},validatedSessionUser:async()=>state.user}));
const url=process.env.TEST_DATABASE_URL;
const enabled=Boolean(url&&/@(localhost|127\.0\.0\.1)[:/]/.test(url));
const APP="https://app.example.test";
describe.skipIf(!enabled)("LINEへの通知とQRチケットの送信（実DB・使い捨てテストDBのみ、LINEは偽の通信）",()=>{
  let db:typeof import("@/server/db").db;let svc:typeof import("@/features/notifications/service");let send:typeof import("@/features/notifications/send-ticket");let tok:typeof import("@/features/tickets/token");let qrRoute:typeof import("@/app/api/line/ticket-qr/[token]/route");let pay:typeof import("@/features/payments/actions");let issue:typeof import("@/features/payments/issue-ticket-actions");let hook:typeof import("@/features/line/webhook");let selfMail:typeof import("@/features/participants/email-self-actions");let regTok:typeof import("@/features/participants/registration-token");
  let adminId="",categoryId="";const run=randomUUID().slice(0,6);let seq=0;
  const calls:{url:string;body:{to?:string;replyToken?:string;messages:{type:string;text?:string;originalContentUrl?:string}[]}}[]=[];let failLine=false;
  const realFetch=globalThis.fetch;
  const pushesTo=(lineId:string)=>calls.filter(c=>c.url.endsWith("/push")&&c.body.to===lineId);
  async function flush(){while(state.after.length){const f=state.after.shift()!;await f()}}
  const form=(o:Record<string,string>)=>{const f=new FormData();for(const [k,v] of Object.entries(o))f.set(k,v);return f};
  async function thrown(fn:()=>Promise<unknown>){try{await fn();return "none"}catch(e){return e instanceof Error?e.message:String(e)}}
  async function mkEvent(o:{line?:boolean;past?:boolean}={}){
    const day=new Date(Date.now()+(o.past?-30:30)*86400000);
    return (await db.event.create({data:{categoryId,name:`LINE${++seq}-${run}`,description:"テスト用イベントです。",eventDate:day,startTime:day,receptionStartTime:day,endTime:new Date(day.getTime()+3600000),venueName:"会場",address:"住所",capacity:50,price:3000,organizer:"主催",managerId:adminId,applicationDeadline:day,cancellationPolicy:"返金不可",bankInformation:"",status:"PUBLISHED",lineNotifications:o.line!==false}})).id;
  }
  async function person(connected=true){const n=++seq;return db.participant.create({data:{name:`LINE参加者${n}`,nameKana:"ライン",phone:`080${String(5e7+n*13+run.charCodeAt(0)*97).padStart(8,"0")}`,email:`ln${n}-${run}@example.com`,lineLinkCode:randomUUID().replace(/-/g,"").slice(0,8).toUpperCase(),...(connected?{lineUserId:`U${run}${n}`,lineConnected:true}:{})}})}
  async function ticket(eventId:string,participantId:string,o:{paid?:boolean}={}){
    const id=randomUUID();const paid=o.paid!==false;
    await db.ticket.create({data:{id,eventId,participantId,ticketNumber:`LN-${run}-${++seq}`,qrTokenHash:tok.hashTicketToken(tok.issueTicketToken(id,1,tok.qrTokenSecret())),status:paid?"ACTIVE":"PROVISIONAL",paymentStatus:paid?"PAID":"UNPAID"}});
    const r=await db.eventRegistration.create({data:{eventId,participantId,ticketId:id,attendanceStatus:paid?"PAID":"APPLIED",applicationSource:"WEB"}});
    return {id,registrationId:r.id};
  }
  const queue=(eventId:string,participantId:string,type:"TICKET"|"APPLICATION"|"PAYMENT_CONFIRMED"|"PAYMENT_REMINDER",at=new Date())=>db.$transaction(tx=>svc.queueParticipantNotification(tx,eventId,participantId,type,at));
  const job=(id:string)=>db.notificationJob.findUniqueOrThrow({where:{id}});
  beforeAll(async()=>{
    Object.assign(process.env,{DATABASE_URL:url,QR_TOKEN_SECRET:"l".repeat(48),LINE_MESSAGING_ACCESS_TOKEN:"test-token",LINE_CHANNEL_SECRET:"test-secret",NEXT_PUBLIC_APP_URL:APP});
    globalThis.fetch=(async(u:RequestInfo|URL,init?:RequestInit)=>{const s=String(u);if(s.startsWith("https://api.line.me/")){calls.push({url:s,body:JSON.parse(String(init?.body??"{}"))});return failLine?new Response("bad",{status:400}):new Response("{}",{status:200})}return realFetch(u,init)}) as typeof fetch;
    ({db}=await import("@/server/db"));svc=await import("@/features/notifications/service");send=await import("@/features/notifications/send-ticket");tok=await import("@/features/tickets/token");qrRoute=await import("@/app/api/line/ticket-qr/[token]/route");pay=await import("@/features/payments/actions");issue=await import("@/features/payments/issue-ticket-actions");hook=await import("@/features/line/webhook");selfMail=await import("@/features/participants/email-self-actions");regTok=await import("@/features/participants/registration-token");
    adminId=(await db.user.create({data:{name:`la-${run}`,email:`la-${run}@example.com`,role:"SUPER_ADMIN"}})).id;
    state.user={id:adminId,role:"SUPER_ADMIN",name:"admin"};
    categoryId=(await db.eventCategory.create({data:{name:`LN-${run}`,slug:`ln-${randomUUID()}`}})).id;
  });
  beforeEach(()=>{calls.length=0;state.after.length=0;failLine=false});
  afterAll(async()=>{globalThis.fetch=realFetch;await db?.$disconnect()});

  it("【不具合の修正】入金確認すると、定期実行がなくても、操作の直後にLINEへ「入金確認」と「電子チケット＋QR画像」が届く",async()=>{
    const ev=await mkEvent();const p=await person();const t=await ticket(ev,p.id,{paid:false});
    expect(await thrown(()=>pay.updatePayment(t.id,form({status:"PAID"})))).toContain("REDIRECT:/payments?notice=saved");
    expect(pushesTo(p.lineUserId!)).toHaveLength(0); // 応答の前には送らない
    await flush();
    const pushes=pushesTo(p.lineUserId!);expect(pushes).toHaveLength(2);
    const ticketPush=pushes.find(c=>c.body.messages.some(m=>m.type==="image"))!;
    expect(ticketPush.body.messages[0].text).toContain("電子チケット");expect(ticketPush.body.messages[0].text).toContain(`${APP}/ticket/`);
    const img=ticketPush.body.messages[1].originalContentUrl!;expect(img.startsWith(`${APP}/api/line/ticket-qr/`)).toBe(true);
    // その画像URLは実際にPNGのQRを返す
    const res=await qrRoute.GET(new Request(img),{params:Promise.resolve({token:img.split("/ticket-qr/")[1]})});
    expect(res.status).toBe(200);expect(res.headers.get("content-type")).toBe("image/png");
    const bytes=new Uint8Array(await res.arrayBuffer());expect([...bytes.slice(0,4)]).toEqual([137,80,78,71]);
    expect(await db.notificationJob.count({where:{eventId:ev,status:"PENDING"}})).toBe(0);
    expect(await db.notificationLog.count({where:{eventId:ev,status:"SENT"}})).toBe(2);
  });
  it("【既存データを守る】過去に溜まった送信待ちは、新しい操作の送信では一切送らない・書き換えない",async()=>{
    const ev=await mkEvent();const p=await person();await ticket(ev,p.id);
    const old=await db.notificationJob.create({data:{eventId:ev,type:"TICKET",scheduledAt:new Date(Date.now()-20*86400000),payload:{participantId:p.id}}});
    const oldApply=await db.notificationJob.create({data:{eventId:ev,type:"APPLICATION",scheduledAt:new Date(Date.now()-3600000),payload:{participantId:p.id}}});
    const id=await queue(ev,p.id,"PAYMENT_CONFIRMED");await flush();
    expect(pushesTo(p.lineUserId!)).toHaveLength(1);expect((await job(id)).status).toBe("SENT");
    for(const j of [old,oldApply])expect(await job(j.id)).toMatchObject({status:"PENDING",attempts:0});
  });
  it("定期実行が始まっても、長く残った古い案内は送らず取り消す。キャンセル済みの申込・入金済みへの催促も送らない",async()=>{
    const ev=await mkEvent();const p=await person();await ticket(ev,p.id);
    const mk=(type:"TICKET"|"APPLICATION"|"PAYMENT_REMINDER",ago:number,pid=p.id)=>db.notificationJob.create({data:{eventId:ev,type,scheduledAt:new Date(Date.now()-ago),payload:{participantId:pid}}});
    const stale=await mk("TICKET",3*86400000),staleApply=await mk("APPLICATION",49*3600000),reminder=await mk("PAYMENT_REMINDER",1000);
    const q=await person();const tq=await ticket(ev,q.id,{paid:false});await db.eventRegistration.update({where:{id:tq.registrationId},data:{attendanceStatus:"CANCELLED"}});const canceled=await mk("APPLICATION",1000,q.id);
    await db.notificationJob.updateMany({where:{eventId:{not:ev},status:"PENDING"},data:{scheduledAt:new Date(Date.now()+365*86400000)}}); // 他のテストの残りは対象外にする
    const r=await svc.processDueNotificationJobs(100);
    expect(r.sent).toBe(0);expect(calls).toHaveLength(0);
    for(const j of [stale,staleApply,reminder,canceled])expect((await job(j.id)).status).toBe("CANCELLED");
    const fresh=await mk("APPLICATION",1000);const r2=await svc.processDueNotificationJobs(100);expect(r2.sent).toBe(1);expect((await job(fresh.id)).status).toBe("SENT");
  });
  it("入金前のチケットには、QR画像を付けない(本文のみ)",async()=>{
    const ev=await mkEvent();const p=await person();await ticket(ev,p.id,{paid:false});
    await queue(ev,p.id,"TICKET");await flush();
    const [c]=pushesTo(p.lineUserId!);expect(c.body.messages.map(m=>m.type)).toEqual(["text"]);
  });
  it("LINE未連携の人の送信待ちは、操作直後の送信では触らずに残す(失敗の記録も作らない)",async()=>{
    const ev=await mkEvent();const p=await person(false);await ticket(ev,p.id);
    const id=await queue(ev,p.id,"TICKET");await flush();
    expect(calls).toHaveLength(0);expect(await job(id)).toMatchObject({status:"PENDING",attempts:0});expect(await db.notificationLog.count({where:{participantId:p.id}})).toBe(0);
  });
  it("未来に送る予定の通知(未入金の催促など)は、すぐには送らない",async()=>{
    const ev=await mkEvent();const p=await person();await ticket(ev,p.id,{paid:false});
    const id=await queue(ev,p.id,"PAYMENT_REMINDER",new Date(Date.now()+3*86400000));await flush();
    expect(calls).toHaveLength(0);expect((await job(id)).status).toBe("PENDING");
  });
  it("LINE側が失敗したときは、失敗を記録して再試行待ちにする",async()=>{
    const ev=await mkEvent();const p=await person();await ticket(ev,p.id);failLine=true;
    const id=await queue(ev,p.id,"TICKET");await flush();
    expect(await job(id)).toMatchObject({status:"PENDING",attempts:1});expect((await job(id)).scheduledAt.getTime()).toBeGreaterThan(Date.now()+10*60000);
    expect(await db.notificationLog.findFirst({where:{participantId:p.id}})).toMatchObject({status:"FAILED"});
  });
  it("管理者の「再送」: イベントのLINE通知がオフでも、連携している方へQRを送り、結果を画面に出す。未連携なら送らない",async()=>{
    const ev=await mkEvent({line:false});const p=await person();const t=await ticket(ev,p.id);
    const r=await thrown(()=>issue.issueAndSendTicket(form({ticketId:t.id,back:`/participants?event=${ev}`})));
    expect(r).toMatch(/notice=ticket_\w+&line=sent$/);
    expect(pushesTo(p.lineUserId!)).toHaveLength(1);expect(pushesTo(p.lineUserId!)[0].body.messages.map(m=>m.type)).toEqual(["text","image"]);
    await flush();expect(pushesTo(p.lineUserId!)).toHaveLength(1); // 二重に送らない
    const q=await person(false);const tq=await ticket(ev,q.id);
    expect(await thrown(()=>issue.issueAndSendTicket(form({ticketId:tq.id,back:"/participants"})))).toMatch(/&line=not_connected$/);
  });
  it("管理者の「発行して送る」: 入金の記録がなくても発行でき、LINE連携の方にはQRが届く。LINE通知がオンでも二重に送らない",async()=>{
    for(const line of [true,false]){
      calls.length=0;state.after.length=0;
      const ev=await mkEvent({line});const p=await person();const t=await ticket(ev,p.id,{paid:false});
      expect(await thrown(()=>issue.issueAndSendTicket(form({ticketId:t.id,basis:"ADVANCE",back:"/participants"})))).toMatch(/&line=sent$/);
      await flush();
      const withImage=pushesTo(p.lineUserId!).filter(c=>c.body.messages.some(m=>m.type==="image"));
      expect(withImage).toHaveLength(1);
    }
  });
  it("LINEに送れる条件と回数の制限: 入金前・取消済み・他の人のチケットは送らない。24時間に5回まで",async()=>{
    const ev=await mkEvent();const p=await person();const t=await ticket(ev,p.id,{paid:false});
    expect(await send.sendTicketToLineNow(t.id)).toBe("not_ready");
    await db.ticket.update({where:{id:t.id},data:{status:"CANCELLED",paymentStatus:"PAID"}});expect(await send.sendTicketToLineNow(t.id)).toBe("not_ready");
    await db.ticket.update({where:{id:t.id},data:{status:"ACTIVE"}});
    for(let i=0;i<5;i++)expect(await send.sendTicketToLineNow(t.id)).toBe("sent");
    expect(await send.sendTicketToLineNow(t.id)).toBe("limit");expect(pushesTo(p.lineUserId!)).toHaveLength(5);
    expect(await send.sendTicketToLineNow(randomUUID())).toBe("not_ready");
  });
  it("マイページの「LINEにQRコードを送る」: 本人のチケットだけを送り、結果を表示する",async()=>{
    const ev=await mkEvent();const p=await person();const t=await ticket(ev,p.id);const token=regTok.issueRegistrationToken(t.registrationId,tok.qrTokenSecret());
    expect(await thrown(()=>selfMail.sendMyTicketLine(form({token})))).toBe(`REDIRECT:/my/${token}?notice=line-ticket-sent`);
    expect(pushesTo(p.lineUserId!)).toHaveLength(1);
    await expect(selfMail.sendMyTicketLine(form({token:"bad.token"}))).rejects.toThrow("INVALID_TOKEN");
  });
  it("LINE連携コードを送って連携すると、これから開催のイベントの有効なチケット(QR)が届く。終了したイベントのチケットは送らない",async()=>{
    const ev=await mkEvent(),past=await mkEvent({past:true});const p=await person(false);await ticket(ev,p.id);await ticket(past,p.id);
    const userId=`Ulink${run}${seq}`;
    await hook.processLineEvents([{type:"message",webhookEventId:randomUUID(),replyToken:"r1",source:{type:"user",userId},message:{type:"text",text:p.lineLinkCode}}]);
    expect(calls.some(c=>c.url.endsWith("/reply"))).toBe(true);
    await flush();
    const pushes=pushesTo(userId);expect(pushes).toHaveLength(1);expect(pushes[0].body.messages.map(m=>m.type)).toEqual(["text","image"]);
  });
  it("QR画像のURLは、正しい署名の有効なチケットだけに画像を返す(改ざん・入金前・取消・譲渡で作り直した後は404)",async()=>{
    const ev=await mkEvent();const p=await person();const t=await ticket(ev,p.id);const secret=tok.qrTokenSecret();
    const get=async(token:string)=>(await qrRoute.GET(new Request(`${APP}/x`),{params:Promise.resolve({token})})).status;
    const good=tok.issueTicketToken(t.id,1,secret);
    expect(await get(good)).toBe(200);expect(await get(good.slice(0,-2)+"xx")).toBe(404);expect(await get("garbage")).toBe(404);
    expect(await get(tok.issueTicketToken(t.id,2,secret))).toBe(404);
    await db.ticket.update({where:{id:t.id},data:{qrTokenVersion:2}});expect(await get(good)).toBe(404);
    await db.ticket.update({where:{id:t.id},data:{qrTokenVersion:1,paymentStatus:"UNPAID"}});expect(await get(good)).toBe(404);
    await db.ticket.update({where:{id:t.id},data:{paymentStatus:"PAID",status:"CANCELLED"}});expect(await get(good)).toBe(404);
  });
  it("LINEのWebhookは署名が正しい通信だけを受け付ける(既存の機能の確認)",async()=>{
    const {POST}=await import("@/app/api/line/webhook/route");
    const body=JSON.stringify({events:[]});const sig=createHmac("sha256","test-secret").update(body).digest("base64");
    expect((await POST(new Request(`${APP}/api/line/webhook`,{method:"POST",body,headers:{"x-line-signature":sig}}))).status).toBe(200);
    expect((await POST(new Request(`${APP}/api/line/webhook`,{method:"POST",body,headers:{"x-line-signature":"wrong"}}))).status).toBe(401);
  });
});
