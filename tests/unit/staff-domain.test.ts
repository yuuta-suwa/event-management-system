import {describe,expect,it} from "vitest";
import {deletedEmailFor,describeChange,diffStaff,isDeletedEmail,parseStaffInput,staffRuleError,type RuleInput} from "@/features/staff/staff-domain";

const ok={name:"山田 太郎",email:"Taro@Example.com",role:"RECEPTION_STAFF",phone:"090-1234-5678",password:"correct-horse-battery"};
describe("スタッフの入力チェック",()=>{
  it("正しい入力は正規化される(メールは小文字、全角の電話も整える)",()=>{
    const r=parseStaffInput({...ok,phone:"０９０‐１２３４‐５６７８",name:"　山田　太郎 "},{requirePassword:true});
    expect(r).toMatchObject({ok:true,values:{name:"山田 太郎",email:"taro@example.com",role:"RECEPTION_STAFF",phone:"090-1234-5678"},password:"correct-horse-battery"});
  });
  it("役割は3つだけ。参加者(PARTICIPANT)などは選べない",()=>{
    for(const role of ["SUPER_ADMIN","EVENT_MANAGER","RECEPTION_STAFF"])expect(parseStaffInput({...ok,role},{requirePassword:true}).ok).toBe(true);
    for(const role of ["PARTICIPANT","admin",""])expect(parseStaffInput({...ok,role},{requirePassword:true})).toMatchObject({ok:false,errors:{role:expect.any(String)}});
  });
  it("不正な入力を項目ごとに弾く",()=>{
    const r=parseStaffInput({name:" ",email:"x@",role:"x",phone:"12",password:"short"},{requirePassword:true});
    expect(r.ok).toBe(false);if(r.ok)return;
    for(const k of ["name","email","role","phone","password"])expect(r.errors).toHaveProperty(k);
  });
  it("パスワードは、登録では必須・12文字以上。修正では空欄なら変更なし",()=>{
    expect(parseStaffInput({...ok,password:""},{requirePassword:true})).toMatchObject({ok:false,errors:{password:expect.any(String)}});
    expect(parseStaffInput({...ok,password:""},{requirePassword:false})).toMatchObject({ok:true,password:null});
    expect(parseStaffInput({...ok,password:"12345678901"},{requirePassword:false}).ok).toBe(false);
    expect(parseStaffInput({...ok,password:"123456789012"},{requirePassword:false})).toMatchObject({ok:true,password:"123456789012"});
    expect(parseStaffInput({...ok,password:"a".repeat(129)},{requirePassword:false}).ok).toBe(false);
  });
  it("電話は任意。「削除済み」用のメールアドレスは登録できない",()=>{
    expect(parseStaffInput({...ok,phone:""},{requirePassword:true})).toMatchObject({ok:true,values:{phone:null}});
    expect(parseStaffInput({...ok,email:"x@deleted.invalid"},{requirePassword:true}).ok).toBe(false);
    expect(isDeletedEmail(deletedEmailFor("abc"))).toBe(true);expect(isDeletedEmail("a@example.com")).toBe(false);
  });
});
describe("変更の差分",()=>{
  const before={name:"A",email:"a@x.com",role:"RECEPTION_STAFF" as const,phone:null};
  it("変わった項目だけを返し、パスワードは「再設定」とだけ記録する(値は残さない)",()=>{
    expect(diffStaff(before,before,false)).toEqual([]);
    const c=diffStaff(before,{...before,role:"EVENT_MANAGER",phone:"090-1111-2222"},true);
    expect(c.map(x=>x.field)).toEqual(["role","phone","password"]);
    expect(c.find(x=>x.field==="password")).toEqual({field:"password",label:"パスワード",before:null,after:"再設定"});
    expect(c.map(describeChange)).toEqual(["役割: 受付スタッフ → イベント管理者","電話番号: （空） → 090-1111-2222","パスワードを再設定"]);
  });
});
describe("安全ルール",()=>{
  const base:RuleInput={op:"UPDATE",self:false,currentRole:"EVENT_MANAGER",currentStatus:"ACTIVE",activeAdmins:2,managedEvents:0,hasHandover:false};
  it("自分自身は、役割の変更・停止・削除ができない(氏名などの変更はできる)",()=>{
    expect(staffRuleError({...base,self:true,newRole:"RECEPTION_STAFF"})).toBe("self_role");
    expect(staffRuleError({...base,self:true,newRole:"EVENT_MANAGER"})).toBeNull();
    expect(staffRuleError({...base,self:true,op:"SUSPEND"})).toBe("self");
    expect(staffRuleError({...base,self:true,op:"DELETE"})).toBe("self");
  });
  it("最後の1人のシステム管理者は、役割を変えたり停止・削除したりできない",()=>{
    const a:RuleInput={...base,currentRole:"SUPER_ADMIN",activeAdmins:1};
    expect(staffRuleError({...a,newRole:"EVENT_MANAGER"})).toBe("last_admin");
    expect(staffRuleError({...a,op:"SUSPEND"})).toBe("last_admin");
    expect(staffRuleError({...a,op:"DELETE"})).toBe("last_admin");
    expect(staffRuleError({...a,newRole:"SUPER_ADMIN"})).toBeNull();
    expect(staffRuleError({...a,activeAdmins:2,newRole:"EVENT_MANAGER"})).toBeNull();
    expect(staffRuleError({...a,currentStatus:"SUSPENDED",op:"DELETE"})).toBeNull(); // すでに停止中なら、有効な管理者の数は減らない
  });
  it("担当イベントがある人を、受付スタッフにする・削除するときは引き継ぎ先が必要。停止や管理者間の変更は不要",()=>{
    const m:RuleInput={...base,managedEvents:3};
    expect(staffRuleError({...m,newRole:"RECEPTION_STAFF"})).toBe("needs_handover");
    expect(staffRuleError({...m,newRole:"RECEPTION_STAFF",hasHandover:true})).toBeNull();
    expect(staffRuleError({...m,op:"DELETE"})).toBe("needs_handover");
    expect(staffRuleError({...m,op:"DELETE",hasHandover:true})).toBeNull();
    expect(staffRuleError({...m,op:"SUSPEND"})).toBeNull();
    expect(staffRuleError({...m,newRole:"SUPER_ADMIN"})).toBeNull();
    expect(staffRuleError({...m,currentRole:"RECEPTION_STAFF",newRole:"RECEPTION_STAFF"})).toBeNull();
  });
});
