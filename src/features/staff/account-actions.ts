"use server";
import {redirect} from "next/navigation";
import {isLocalDemo,requireUser} from "@/server/authz";
import {createStaffAccount,deleteStaffAccount,setStaffStatus,updateStaffAccount} from "./staff-service";
import {STAFF_ERROR_MESSAGE} from "./staff-domain";

export type StaffFormState={message?:string;errors?:Record<string,string>;values?:Record<string,string>};
const FIELDS=["name","email","role","phone","password"] as const;
const keep=(f:FormData)=>Object.fromEntries(FIELDS.filter(k=>k!=="password").map(k=>[k,String(f.get(k)??"")]));
const str=(f:FormData,k:string)=>{const v=f.get(k);return typeof v==="string"?v:""};

/** スタッフの登録(システム管理者のみ)。入力ミス・メールの重複は、入力を残したままエラーを返す。 */
export async function registerStaff(_:StaffFormState,formData:FormData):Promise<StaffFormState>{
  const user=await requireUser(["SUPER_ADMIN"]);
  const values=keep(formData);
  if(isLocalDemo())redirect("/staff?notice=demo");
  const res=await createStaffAccount(user,Object.fromEntries(formData));
  if(res.ok)redirect("/staff?notice=created");
  return {message:STAFF_ERROR_MESSAGE[res.error]??"登録できませんでした。もう一度お試しください。",errors:res.fieldErrors,values};
}

const back=(id:string,kind:"notice"|"error",code:string,detail?:string)=>`/staff/edit?id=${encodeURIComponent(id)}&${kind}=${code}${detail?`&detail=${encodeURIComponent(detail)}`:""}`;
/** スタッフの登録内容の修正(氏名・メール・役割・電話・パスワードの再設定)。担当イベントの引き継ぎ先も指定できる。 */
export async function updateStaff(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN"]);
  const id=str(formData,"userId");
  if(isLocalDemo())redirect("/staff?notice=demo");
  const res=await updateStaffAccount(user,{userId:id,fields:Object.fromEntries(formData),handoverTo:str(formData,"handoverTo")||undefined,memo:str(formData,"memo")});
  if(res.ok)redirect(back(id,"notice","updated"));
  redirect(back(id,"error",res.error,res.fieldErrors?Object.values(res.fieldErrors)[0]:undefined));
}
/** 利用の停止・再開。 */
export async function changeStaffStatus(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN"]);
  const id=str(formData,"userId"),status=str(formData,"status");
  if(isLocalDemo())redirect("/staff?notice=demo");
  const res=await setStaffStatus(user,{userId:id,status:status==="ACTIVE"?"ACTIVE":"SUSPENDED",memo:str(formData,"memo")});
  if(res.ok)redirect(back(id,"notice",res.status==="SUSPENDED"?"suspended":"resumed"));
  redirect(back(id,"error",res.error));
}
/** スタッフの削除。記録がない人は完全に削除、記録が残っている人は「削除済み」にする。 */
export async function removeStaff(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN"]);
  const id=str(formData,"userId");
  if(isLocalDemo())redirect("/staff?notice=demo");
  if(str(formData,"confirm")!=="on")redirect(back(id,"error","confirm_required"));
  const res=await deleteStaffAccount(user,{userId:id,handoverTo:str(formData,"handoverTo")||undefined,memo:str(formData,"memo")});
  if(res.ok)redirect(`/staff?notice=${res.mode==="DELETED"?"deleted":"archived"}`);
  redirect(back(id,"error",res.error));
}
