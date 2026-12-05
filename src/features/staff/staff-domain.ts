/** スタッフ(ログインして運営する人)の管理: 役割・入力チェック・安全ルール。純粋なルールでDBは触らない。 */
import {normalizeEmail,normalizeName,normalizePhone,phoneDigits} from "@/features/transfers/holder";

export type StaffRole="SUPER_ADMIN"|"EVENT_MANAGER"|"RECEPTION_STAFF";
export const STAFF_ROLES:readonly StaffRole[]=["SUPER_ADMIN","EVENT_MANAGER","RECEPTION_STAFF"];
export const ROLE_LABEL:Record<StaffRole,string>={SUPER_ADMIN:"システム管理者",EVENT_MANAGER:"イベント管理者",RECEPTION_STAFF:"受付スタッフ"};
export const ROLE_HINT:Record<StaffRole,string>={
  SUPER_ADMIN:"すべての機能・すべてのイベントを扱えます（スタッフ管理も）",
  EVENT_MANAGER:"担当するイベントの管理（参加者・入金・受付・帳簿など）",
  RECEPTION_STAFF:"受付・集金などの現場の作業",
};
export const STATUS_LABEL:Record<string,string>={ACTIVE:"有効",SUSPENDED:"停止中",INVITED:"招待中"};
export const isStaffRole=(v:unknown):v is StaffRole=>typeof v==="string"&&(STAFF_ROLES as readonly string[]).includes(v);

/** 「削除済み」のスタッフは、ログインできず、メールアドレスをこの形に置き換えて空ける(履歴に残る名前は変えない)。 */
export const DELETED_EMAIL_DOMAIN="deleted.invalid";
export const deletedEmailFor=(userId:string)=>`deleted-${userId}@${DELETED_EMAIL_DOMAIN}`;
export const isDeletedEmail=(email:string)=>email.toLowerCase().endsWith(`@${DELETED_EMAIL_DOMAIN}`);

export const PASSWORD_MIN=12,PASSWORD_MAX=128;
export type StaffValues={name:string;email:string;role:StaffRole;phone:string|null};
export type ParseResult={ok:true;values:StaffValues;password:string|null}|{ok:false;errors:Record<string,string>};
/** フォームの入力を検証する。パスワードは、新規登録では必須、修正では空欄なら変更しない。 */
export function parseStaffInput(raw:Record<string,unknown>,opts:{requirePassword:boolean}):ParseResult{
  const s=(k:string)=>typeof raw[k]==="string"?(raw[k] as string):"";
  const errors:Record<string,string>={};
  const name=normalizeName(s("name"));
  if(!name)errors.name="氏名を入力してください";else if(name.length>80)errors.name="氏名は80文字以内にしてください";
  const email=normalizeEmail(s("email"));
  if(!email)errors.email="メールアドレスを入力してください";
  else if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)||email.length>200)errors.email="メールアドレスを確認してください";
  else if(isDeletedEmail(email))errors.email="このメールアドレスは使えません";
  const role=s("role");
  if(!isStaffRole(role))errors.role="役割を選んでください";
  const phoneRaw=s("phone").trim();
  const phone=phoneRaw?normalizePhone(phoneRaw):"";
  if(phone&&(phoneDigits(phone).length<8||phone.length>20||!/^[0-9+()-]+$/.test(phone)))errors.phone="電話番号を確認してください";
  const pw=s("password");
  let password:string|null=null;
  if(pw===""){if(opts.requirePassword)errors.password=`パスワードは${PASSWORD_MIN}文字以上で入力してください`}
  else if(pw.length<PASSWORD_MIN)errors.password=`パスワードは${PASSWORD_MIN}文字以上にしてください`;
  else if(pw.length>PASSWORD_MAX)errors.password=`パスワードは${PASSWORD_MAX}文字以内にしてください`;
  else password=pw;
  if(Object.keys(errors).length>0)return {ok:false,errors};
  return {ok:true,values:{name,email,role:role as StaffRole,phone:phone||null},password};
}

export type Change={field:string;label:string;before:string|null;after:string|null};
const FIELD_LABEL:Record<string,string>={name:"氏名",email:"メールアドレス",role:"役割",phone:"電話番号",password:"パスワード",status:"状態"};
export function diffStaff(before:StaffValues,after:StaffValues,passwordChanged:boolean):Change[]{
  const out:Change[]=[];
  for(const k of ["name","email","role","phone"] as const){
    const b=before[k]??null,a=after[k]??null;
    if(b!==a)out.push({field:k,label:FIELD_LABEL[k],before:b,after:a});
  }
  if(passwordChanged)out.push({field:"password",label:FIELD_LABEL.password,before:null,after:"再設定"});
  return out;
}
export function describeChange(c:Change){
  const show=(f:string,v:string|null)=>v===null||v===""?"（空）":f==="role"?(ROLE_LABEL[v as StaffRole]??v):f==="status"?(STATUS_LABEL[v]??v):v;
  return c.field==="password"?"パスワードを再設定":`${c.label}: ${show(c.field,c.before)} → ${show(c.field,c.after)}`;
}

export type RuleInput={
  op:"UPDATE"|"SUSPEND"|"DELETE";
  self:boolean;
  currentRole:StaffRole;currentStatus:string;
  newRole?:StaffRole;
  activeAdmins:number;         // いま有効なシステム管理者の人数(対象を含む)
  managedEvents:number;        // 対象が担当しているイベントの数
  hasHandover:boolean;         // 引き継ぎ先が指定されているか
};
export type RuleError="self"|"self_role"|"last_admin"|"needs_handover";
/** 安全ルール: 自分自身の役割変更・停止・削除はできない。最後の1人のシステム管理者は外せない。担当イベントがある人を、イベント管理者でなくす/削除するときは、引き継ぎ先が必要。 */
export function staffRuleError(i:RuleInput):RuleError|null{
  if(i.self&&i.op!=="UPDATE")return "self";
  if(i.self&&i.op==="UPDATE"&&i.newRole&&i.newRole!==i.currentRole)return "self_role";
  const losesAdmin=i.currentRole==="SUPER_ADMIN"&&i.currentStatus==="ACTIVE"&&(i.op!=="UPDATE"||(i.newRole!==undefined&&i.newRole!=="SUPER_ADMIN"));
  if(losesAdmin&&i.activeAdmins<=1)return "last_admin";
  const stopsManaging=i.op==="DELETE"||(i.op==="UPDATE"&&i.newRole==="RECEPTION_STAFF"&&i.currentRole!=="RECEPTION_STAFF");
  if(stopsManaging&&i.managedEvents>0&&!i.hasHandover)return "needs_handover";
  return null;
}

export const STAFF_ERROR_MESSAGE:Record<string,string>={
  forbidden:"スタッフを管理できるのは、システム管理者だけです。",
  not_found:"スタッフが見つかりません（削除済みの可能性があります）。",
  invalid:"入力内容を確認してください。",
  email_taken:"このメールアドレスは、すでに登録されています。",
  no_change:"変更がありません。",
  self:"ご自身のアカウントは、停止・削除できません（別のシステム管理者が操作してください）。",
  self_role:"ご自身の役割は変更できません（別のシステム管理者が操作してください）。",
  last_admin:"最後の1人のシステム管理者は、役割の変更・停止・削除ができません。先に別のシステム管理者を登録してください。",
  needs_handover:"担当しているイベントがあります。「担当イベントの引き継ぎ先」を選んでください。",
  bad_handover:"引き継ぎ先は、有効なシステム管理者かイベント管理者を選んでください。",
  conflict:"他の操作と競合しました。もう一度お試しください。",
};
