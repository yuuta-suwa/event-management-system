import {afterAll,beforeAll,describe,expect,it,vi} from "vitest";
import {randomUUID} from "node:crypto";
import {compare} from "bcryptjs";
const state=vi.hoisted(()=>({user:{id:"",role:"SUPER_ADMIN",name:"x"} as {id:string;role:string;name:string}|null}));
vi.mock("next/navigation",()=>({redirect:(url:string)=>{throw new Error(`REDIRECT:${url}`)}}));
vi.mock("next/cache",()=>({revalidatePath:()=>{}}));
vi.mock("@/server/authz",()=>({isLocalDemo:()=>false,requireUser:async(roles?:string[])=>{if(!state.user)throw new Error("UNAUTH");if(roles&&!roles.includes(state.user.role))throw new Error("FORBIDDEN");return state.user},validatedSessionUser:async()=>state.user}));
const url=process.env.TEST_DATABASE_URL;
const enabled=Boolean(url&&/@(localhost|127\.0\.0\.1)[:/]/.test(url));
describe.skipIf(!enabled)("スタッフ管理: 登録・修正・停止・削除（実DB・使い捨てテストDBのみ）",()=>{
  let db:typeof import("@/server/db").db;let svc:typeof import("@/features/staff/staff-service");let act:typeof import("@/features/staff/account-actions");let data:typeof import("@/features/staff/data");
  const u:Record<string,{id:string;role:string;name:string}>={};const run=randomUUID().slice(0,6);let seq=0;let categoryId="";
  const PW="correct-horse-battery";
  const as=(k:string)=>{state.user=u[k]};
  const form=(o:Record<string,string>)=>{const f=new FormData();for(const [k,v] of Object.entries(o))f.set(k,v);return f};
  async function thrown(fn:()=>Promise<unknown>){try{await fn();return "none"}catch(e){return e instanceof Error?e.message:String(e)}}
  const mail=(k:string)=>`${k}-${run}@example.com`;
  async function newStaff(role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF",name=`職員${++seq}-${run}`){
    const r=await svc.createStaffAccount(u.admin,{name,email:mail(`s${seq}`),role,password:PW,phone:""});
    if(!r.ok)throw new Error(r.error);return {id:r.userId,email:mail(`s${seq}`),name};
  }
  async function mkEvent(managerId:string,name:string){
    const day=new Date(Date.now()+30*86400000);
    return (await db.event.create({data:{categoryId,name:`${name}-${run}`,description:"テスト用イベントです。",eventDate:day,startTime:day,receptionStartTime:day,endTime:new Date(day.getTime()+3600000),venueName:"会場",address:"住所",capacity:5,price:1000,organizer:"主催",applicationDeadline:day,cancellationPolicy:"返金不可",bankInformation:"",status:"PUBLISHED",managerId}})).id;
  }
  beforeAll(async()=>{
    Object.assign(process.env,{DATABASE_URL:url});
    ({db}=await import("@/server/db"));svc=await import("@/features/staff/staff-service");act=await import("@/features/staff/account-actions");data=await import("@/features/staff/data");
    const mk=async(key:string,role:"SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF")=>{const x=await db.user.create({data:{name:`${key}-${run}`,email:mail(key),role,staffProfile:{create:{displayName:`${key}-${run}`}}}});u[key]={id:x.id,role,name:x.name}};
    await Promise.all([mk("admin","SUPER_ADMIN"),mk("admin2","SUPER_ADMIN"),mk("mgr","EVENT_MANAGER"),mk("recep","RECEPTION_STAFF")]);
    categoryId=(await db.eventCategory.create({data:{name:`ST-${run}`,slug:`st-${randomUUID()}`}})).id;
  });
  afterAll(async()=>{await db?.$disconnect()});

  it("3つの役割(システム管理者・イベント管理者・受付スタッフ)でスタッフを登録できる。パスワードは暗号化され、履歴に残る",async()=>{
    for(const role of ["SUPER_ADMIN","EVENT_MANAGER","RECEPTION_STAFF"] as const){
      const n=`登録${role}-${run}`;
      const r=await svc.createStaffAccount(u.admin,{name:n,email:mail(role.toLowerCase()),role,password:PW,phone:"090-1234-5678"});
      expect(r.ok).toBe(true);if(!r.ok)return;
      const row=await db.user.findUniqueOrThrow({where:{id:r.userId},include:{staffProfile:true}});
      expect(row).toMatchObject({name:n,email:mail(role.toLowerCase()),role,status:"ACTIVE"});
      expect(row.staffProfile).toMatchObject({displayName:n,phone:"090-1234-5678",active:true});
      expect(row.passwordHash).not.toBe(PW);expect(await compare(PW,row.passwordHash!)).toBe(true);
      expect(await db.auditLog.count({where:{action:"STAFF_CREATED",entityId:r.userId,actorId:u.admin.id}})).toBe(1);
    }
  });
  it("登録できるのはシステム管理者だけ。イベント管理者・受付スタッフ・偽のIDは不可",async()=>{
    const before=await db.user.count();
    for(const k of ["mgr","recep"])expect(await svc.createStaffAccount(u[k],{name:"x",email:mail("no"),role:"RECEPTION_STAFF",password:PW})).toEqual({ok:false,error:"forbidden"});
    expect(await svc.createStaffAccount({id:"nobody"},{name:"x",email:mail("no"),role:"RECEPTION_STAFF",password:PW})).toEqual({ok:false,error:"forbidden"});
    expect(await db.user.count()).toBe(before);
  });
  it("入力ミス・メールの重複(大文字小文字を区別しない)・短いパスワード・参加者の役割は登録できない",async()=>{
    const before=await db.user.count();
    expect(await svc.createStaffAccount(u.admin,{name:"",email:"bad",role:"RECEPTION_STAFF",password:"short"})).toMatchObject({ok:false,error:"invalid",fieldErrors:{name:expect.any(String),email:expect.any(String),password:expect.any(String)}});
    expect(await svc.createStaffAccount(u.admin,{name:"x",email:mail("ok1"),role:"PARTICIPANT",password:PW})).toMatchObject({ok:false,error:"invalid",fieldErrors:{role:expect.any(String)}});
    expect(await svc.createStaffAccount(u.admin,{name:"重複",email:mail("MGR").toUpperCase(),role:"RECEPTION_STAFF",password:PW})).toEqual({ok:false,error:"email_taken"});
    expect(await db.user.count()).toBe(before);
  });
  it("修正: 氏名・メール・役割・電話・パスワードを直せる。ログイン名(メール)は小文字で保存。履歴に変更前後が残り、パスワードの値は残らない",async()=>{
    const s=await newStaff("RECEPTION_STAFF");
    const r=await svc.updateStaffAccount(u.admin,{userId:s.id,fields:{name:"改名 花子",email:mail("NEWMAIL").toUpperCase(),role:"EVENT_MANAGER",phone:"080-1111-2222",password:"another-long-password"},memo:"担当替え"});
    expect(r.ok&&r.changes.map(c=>c.field)).toEqual(["name","email","role","phone","password"]);
    const row=await db.user.findUniqueOrThrow({where:{id:s.id},include:{staffProfile:true}});
    expect(row).toMatchObject({name:"改名 花子",email:mail("newmail"),role:"EVENT_MANAGER"});expect(row.staffProfile).toMatchObject({displayName:"改名 花子",phone:"080-1111-2222"});
    expect(await compare("another-long-password",row.passwordHash!)).toBe(true);expect(await compare(PW,row.passwordHash!)).toBe(false);
    const log=await db.auditLog.findFirstOrThrow({where:{action:"STAFF_UPDATED",entityId:s.id}});
    expect(log.actorId).toBe(u.admin.id);expect(log.before).toMatchObject({name:s.name,role:"RECEPTION_STAFF"});expect(JSON.stringify(log)).not.toContain("another-long-password");
    const h=await svc.listStaffHistory(s.id);expect(h[0].summary).toEqual(expect.arrayContaining(["役割: 受付スタッフ → イベント管理者","パスワードを再設定"]));expect(h[0].memo).toBe("担当替え");expect(h.at(-1)!.summary[0]).toContain("登録");
  });
  it("修正できない場合: 変更なし・メール重複・入力ミス・存在しない人・権限なし。パスワード欄が空なら変更しない",async()=>{
    const s=await newStaff("RECEPTION_STAFF");const base={name:s.name,email:s.email,role:"RECEPTION_STAFF",phone:"",password:""};
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:base})).toEqual({ok:false,error:"no_change"});
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:{...base,email:mail("mgr")}})).toEqual({ok:false,error:"email_taken"});
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:{...base,name:"",password:"short"}})).toMatchObject({ok:false,error:"invalid"});
    expect(await svc.updateStaffAccount(u.admin,{userId:randomUUID(),fields:{...base,name:"x"}})).toEqual({ok:false,error:"not_found"});
    expect(await svc.updateStaffAccount(u.mgr,{userId:s.id,fields:{...base,name:"乗っ取り"}})).toEqual({ok:false,error:"forbidden"});
    expect((await db.user.findUniqueOrThrow({where:{id:s.id}})).name).toBe(s.name);
    const ok=await svc.updateStaffAccount(u.admin,{userId:s.id,fields:{...base,name:"名前だけ変更"}});expect(ok.ok).toBe(true);
    expect(await compare(PW,(await db.user.findUniqueOrThrow({where:{id:s.id}})).passwordHash!)).toBe(true); // パスワードは変わらない
  });
  it("安全ルール: 自分の役割は変えられない(名前は変えられる)。最後の1人のシステム管理者は外せない",async()=>{
    const row=async(id:string)=>({name:(await db.user.findUniqueOrThrow({where:{id}})).name});
    const me=await db.user.findUniqueOrThrow({where:{id:u.admin.id}});
    expect(await svc.updateStaffAccount(u.admin,{userId:u.admin.id,fields:{name:me.name,email:me.email,role:"RECEPTION_STAFF"}})).toEqual({ok:false,error:"self_role"});
    expect((await svc.updateStaffAccount(u.admin,{userId:u.admin.id,fields:{name:`${me.name}(改)`,email:me.email,role:"SUPER_ADMIN"}})).ok).toBe(true);
    expect(await row(u.admin.id)).toEqual({name:`${me.name}(改)`});
    // 有効なシステム管理者を1人だけにして、最後の1人を外そうとする(他のテストの管理者は一時的に停止して確認し、戻す)
    const others=await db.user.findMany({where:{role:"SUPER_ADMIN",status:"ACTIVE",id:{not:u.admin2.id}},select:{id:true}});
    await db.user.updateMany({where:{id:{in:others.map(o=>o.id)}},data:{status:"SUSPENDED"}});
    try{
      const a2=await db.user.findUniqueOrThrow({where:{id:u.admin2.id}});
      expect(await svc.updateStaffAccount(u.admin,{userId:a2.id,fields:{name:a2.name,email:a2.email,role:"EVENT_MANAGER"}})).toEqual({ok:false,error:"last_admin"});
      expect(await svc.setStaffStatus(u.admin,{userId:a2.id,status:"SUSPENDED"})).toEqual({ok:false,error:"last_admin"});
      expect(await svc.deleteStaffAccount(u.admin,{userId:a2.id})).toEqual({ok:false,error:"last_admin"});
      expect((await db.user.findUniqueOrThrow({where:{id:a2.id}})).role).toBe("SUPER_ADMIN");
    }finally{await db.user.updateMany({where:{id:{in:others.map(o=>o.id)}},data:{status:"ACTIVE"}})}
  });
  it("担当イベントがある人を受付スタッフにするには、引き継ぎ先が必要。引き継ぐと担当イベントが移る。管理者どうしの変更は引き継ぎ不要",async()=>{
    const s=await newStaff("EVENT_MANAGER");const ev1=await mkEvent(s.id,"担当1"),ev2=await mkEvent(s.id,"担当2");
    const f={name:s.name,email:s.email,role:"RECEPTION_STAFF",phone:""};
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:f})).toEqual({ok:false,error:"needs_handover"});
    const sus=await newStaff("EVENT_MANAGER");await svc.setStaffStatus(u.admin,{userId:sus.id,status:"SUSPENDED"});
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:f,handoverTo:sus.id})).toEqual({ok:false,error:"bad_handover"}); // 停止中の人は引き継ぎ先にできない
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:f,handoverTo:s.id})).toEqual({ok:false,error:"bad_handover"});
    expect((await db.user.findUniqueOrThrow({where:{id:s.id}})).role).toBe("EVENT_MANAGER");
    expect((await svc.updateStaffAccount(u.admin,{userId:s.id,fields:f,handoverTo:u.mgr.id})).ok).toBe(true);
    expect((await db.event.findMany({where:{id:{in:[ev1,ev2]}}})).map(e=>e.managerId)).toEqual([u.mgr.id,u.mgr.id]);
    expect(await db.auditLog.count({where:{action:"STAFF_EVENTS_HANDED_OVER",entityId:s.id}})).toBe(1);
    // 管理者どうし(イベント管理者→システム管理者)は担当イベントがあっても引き継ぎ不要
    const m=await newStaff("EVENT_MANAGER");await mkEvent(m.id,"担当3");
    expect((await svc.updateStaffAccount(u.admin,{userId:m.id,fields:{name:m.name,email:m.email,role:"SUPER_ADMIN",phone:""}})).ok).toBe(true);
  });
  it("利用の停止・再開: 停止するとログインできない状態になり、セッションも消える。担当割当などの選択肢にも出ない。自分は停止できない",async()=>{
    const s=await newStaff("RECEPTION_STAFF");
    await db.session.create({data:{sessionToken:`tok-${run}-${s.id}`,userId:s.id,expires:new Date(Date.now()+3600000)}});
    expect(await svc.setStaffStatus(u.admin,{userId:s.id,status:"SUSPENDED",memo:"休職"})).toEqual({ok:true,status:"SUSPENDED"});
    expect(await db.user.findUniqueOrThrow({where:{id:s.id},include:{staffProfile:true}})).toMatchObject({status:"SUSPENDED",staffProfile:{active:false}});
    expect(await db.session.count({where:{userId:s.id}})).toBe(0);
    expect((await data.listStaff()).some(x=>x.displayName===s.name)).toBe(false);
    expect(await svc.setStaffStatus(u.admin,{userId:s.id,status:"SUSPENDED"})).toEqual({ok:false,error:"no_change"});
    expect(await svc.setStaffStatus(u.admin,{userId:s.id,status:"ACTIVE"})).toEqual({ok:true,status:"ACTIVE"});
    expect(await db.user.findUniqueOrThrow({where:{id:s.id},include:{staffProfile:true}})).toMatchObject({status:"ACTIVE",staffProfile:{active:true}});
    expect((await data.listStaff()).some(x=>x.displayName===s.name)).toBe(true);
    expect(await svc.setStaffStatus(u.admin,{userId:u.admin.id,status:"SUSPENDED"})).toEqual({ok:false,error:"self"});
    expect(await svc.setStaffStatus(u.mgr,{userId:s.id,status:"SUSPENDED"})).toEqual({ok:false,error:"forbidden"});
    const h=await svc.listStaffHistory(s.id);expect(h.map(x=>x.action).slice(0,2)).toEqual(["STAFF_RESUMED","STAFF_SUSPENDED"]);expect(h[1].memo).toBe("休職");
  });
  it("削除(記録なし): 完全に削除される。登録直後の入力ミスのアカウントなど。履歴に削除前の内容が残る",async()=>{
    const s=await newStaff("RECEPTION_STAFF");
    const r=await svc.deleteStaffAccount(u.admin,{userId:s.id,memo:"登録ミス"});
    expect(r).toEqual({ok:true,mode:"DELETED"});
    expect(await db.user.findUnique({where:{id:s.id}})).toBeNull();expect(await db.staffProfile.findUnique({where:{userId:s.id}})).toBeNull();
    const log=await db.auditLog.findFirstOrThrow({where:{action:"STAFF_DELETED",entityId:s.id}});
    expect(log).toMatchObject({actorId:u.admin.id});expect(log.before).toMatchObject({name:s.name,email:s.email,role:"RECEPTION_STAFF"});
    expect(await svc.getStaffAccount(s.id)).toBeNull();
    // 同じメールアドレスで、あらためて登録できる
    expect((await svc.createStaffAccount(u.admin,{name:"再登録",email:s.email,role:"RECEPTION_STAFF",password:PW})).ok).toBe(true);
  });
  it("削除(記録あり): 完全には消さず「削除済み」にする。ログイン不可・メールが空く・名前と過去の記録は残る・担当は無効になる",async()=>{
    const s=await newStaff("RECEPTION_STAFF");
    await db.auditLog.create({data:{actorId:s.id,action:"CHECKIN_TEST",entityType:"Ticket",entityId:"t"}}); // 操作した記録がある
    await db.session.create({data:{sessionToken:`tok2-${run}-${s.id}`,userId:s.id,expires:new Date(Date.now()+3600000)}});
    const ev=await mkEvent(u.mgr.id,"割当");await db.eventRoleAssignment.create({data:{eventId:ev,userId:s.id,role:"COLLECTOR",assignedBy:u.admin.id}});
    const r=await svc.deleteStaffAccount(u.admin,{userId:s.id,memo:"退職"});
    expect(r).toEqual({ok:true,mode:"ARCHIVED"});
    const row=await db.user.findUniqueOrThrow({where:{id:s.id},include:{staffProfile:true}});
    expect(row).toMatchObject({name:s.name,status:"SUSPENDED",passwordHash:null,email:`deleted-${s.id}@deleted.invalid`,staffProfile:{active:false,displayName:s.name}});
    expect(await db.session.count({where:{userId:s.id}})).toBe(0);
    expect((await db.eventRoleAssignment.findFirstOrThrow({where:{userId:s.id}})).active).toBe(false);
    expect(await db.auditLog.count({where:{actorId:s.id}})).toBe(1); // 過去の記録(操作者)は残る
    expect((await svc.listStaffAccounts()).find(x=>x.id===s.id)).toMatchObject({archived:true,name:s.name});
    expect(await svc.getStaffAccount(s.id)).toMatchObject({archived:true});
    expect(await svc.updateStaffAccount(u.admin,{userId:s.id,fields:{name:"x",email:"y@example.com",role:"RECEPTION_STAFF"}})).toEqual({ok:false,error:"not_found"}); // 削除済みは編集できない
    expect(await svc.deleteStaffAccount(u.admin,{userId:s.id})).toEqual({ok:false,error:"not_found"});
    const log=await db.auditLog.findFirstOrThrow({where:{action:"STAFF_ARCHIVED",entityId:s.id}});expect(log.before).toMatchObject({email:s.email});
    // 元のメールアドレスは空き、あらためて登録できる(別のアカウントとして)
    const again=await svc.createStaffAccount(u.admin,{name:"同じメールで再登録",email:s.email,role:"RECEPTION_STAFF",password:PW});expect(again.ok).toBe(true);
    expect(again.ok&&again.userId).not.toBe(s.id);
  });
  it("削除: 担当イベントがあるときは引き継ぎ先が必須。引き継ぐと担当が移る。自分は削除できない・権限のない人は削除できない",async()=>{
    const s=await newStaff("EVENT_MANAGER");const e1=await mkEvent(s.id,"削除担当1");
    expect(await svc.deleteStaffAccount(u.admin,{userId:s.id})).toEqual({ok:false,error:"needs_handover"});
    expect((await db.user.findUnique({where:{id:s.id}}))).not.toBeNull();
    expect(await svc.deleteStaffAccount(u.admin,{userId:s.id,handoverTo:"nope"})).toEqual({ok:false,error:"bad_handover"});
    const r=await svc.deleteStaffAccount(u.admin,{userId:s.id,handoverTo:u.mgr.id});
    expect(r.ok).toBe(true);expect((await db.event.findUniqueOrThrow({where:{id:e1}})).managerId).toBe(u.mgr.id);
    expect(await svc.deleteStaffAccount(u.admin,{userId:u.admin.id})).toEqual({ok:false,error:"self"});
    const t=await newStaff("RECEPTION_STAFF");
    expect(await svc.deleteStaffAccount(u.mgr,{userId:t.id})).toEqual({ok:false,error:"forbidden"});expect(await svc.deleteStaffAccount({id:"nobody"},{userId:t.id})).toEqual({ok:false,error:"forbidden"});
    expect(await db.user.findUnique({where:{id:t.id}})).not.toBeNull();
  });
  it("参加者のアカウントは、スタッフ管理の対象外(一覧に出ず、編集・削除できない)",async()=>{
    const p=await db.user.create({data:{name:`参加者-${run}`,email:mail("part"),role:"PARTICIPANT"}});
    expect((await svc.listStaffAccounts()).some(x=>x.id===p.id)).toBe(false);
    expect(await svc.getStaffAccount(p.id)).toBeNull();
    expect(await svc.deleteStaffAccount(u.admin,{userId:p.id})).toEqual({ok:false,error:"not_found"});
    expect(await svc.updateStaffAccount(u.admin,{userId:p.id,fields:{name:"x",email:"zz@example.com",role:"RECEPTION_STAFF"}})).toEqual({ok:false,error:"not_found"});
    expect(await db.user.findUnique({where:{id:p.id}})).not.toBeNull();
  });
  it("画面のServer Action: 登録は入力を残したままエラー、成功は一覧へ。修正・停止・削除も結果の画面へ。システム管理者以外は拒否",async()=>{
    as("admin");
    const bad=await act.registerStaff({},form({name:"",email:"bad",role:"RECEPTION_STAFF",phone:"",password:"x"}));
    expect(bad).toMatchObject({message:"入力内容を確認してください。",errors:{name:expect.any(String)},values:{email:"bad",role:"RECEPTION_STAFF"}});
    expect((bad.values as Record<string,string>).password).toBeUndefined(); // パスワードは画面に戻さない
    expect(await thrown(()=>act.registerStaff({},form({name:`画面登録-${run}`,email:mail("gamen"),role:"EVENT_MANAGER",phone:"",password:PW})))).toBe("REDIRECT:/staff?notice=created");
    const g=await db.user.findUniqueOrThrow({where:{email:mail("gamen")}});expect(g.role).toBe("EVENT_MANAGER");
    expect((await act.registerStaff({},form({name:"重複",email:mail("gamen"),role:"RECEPTION_STAFF",phone:"",password:PW}))).message).toBe("このメールアドレスは、すでに登録されています。");
    expect(await thrown(()=>act.updateStaff(form({userId:g.id,name:"画面改名",email:g.email,role:"EVENT_MANAGER",phone:"",password:"",memo:""})))).toBe(`REDIRECT:/staff/edit?id=${g.id}&notice=updated`);
    expect(await thrown(()=>act.updateStaff(form({userId:g.id,name:"画面改名",email:g.email,role:"EVENT_MANAGER",phone:"",password:"",memo:""})))).toBe(`REDIRECT:/staff/edit?id=${g.id}&error=no_change`);
    expect(await thrown(()=>act.changeStaffStatus(form({userId:g.id,status:"SUSPENDED"})))).toBe(`REDIRECT:/staff/edit?id=${g.id}&notice=suspended`);
    expect(await thrown(()=>act.changeStaffStatus(form({userId:g.id,status:"ACTIVE"})))).toBe(`REDIRECT:/staff/edit?id=${g.id}&notice=resumed`);
    expect(await thrown(()=>act.removeStaff(form({userId:g.id})))).toBe(`REDIRECT:/staff/edit?id=${g.id}&error=confirm_required`); // 確認のチェックなしでは削除しない
    expect(await db.user.findUnique({where:{id:g.id}})).not.toBeNull();
    expect(await thrown(()=>act.removeStaff(form({userId:g.id,confirm:"on"})))).toBe("REDIRECT:/staff?notice=deleted"); // この人が「操作した」記録は無い(登録・修正の記録は管理者が操作したもの)→完全削除
  });
  it("画面のServer Action: システム管理者以外は拒否される",async()=>{
    for(const k of ["mgr","recep"]){
      as(k);
      expect(await thrown(()=>act.registerStaff({},form({name:"x",email:mail("zz"),role:"RECEPTION_STAFF",phone:"",password:PW})))).toBe("FORBIDDEN");
      expect(await thrown(()=>act.updateStaff(form({userId:u.recep.id,name:"x",email:"a@b.co",role:"RECEPTION_STAFF"})))).toBe("FORBIDDEN");
      expect(await thrown(()=>act.changeStaffStatus(form({userId:u.recep.id,status:"SUSPENDED"})))).toBe("FORBIDDEN");
      expect(await thrown(()=>act.removeStaff(form({userId:u.recep.id,confirm:"on"})))).toBe("FORBIDDEN");
    }
    expect(await db.user.findUniqueOrThrow({where:{id:u.recep.id}})).toMatchObject({status:"ACTIVE"});
  });
});
