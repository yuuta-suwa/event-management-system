"use server";
import {redirect} from "next/navigation";
import {requireUser} from "@/server/authz";
import {applyRosterEdit} from "./edit-service";
import {changeTicketQuantity} from "@/features/tickets/quantity-service";

export async function editRosterEntry(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN","EVENT_MANAGER"]);
  const raw=Object.fromEntries(formData) as Record<string,unknown>;
  const registrationId=String(raw.registrationId??"");
  const res=await applyRosterEdit(user,{registrationId,reason:raw.reason,fields:raw,snapshot:typeof raw.snapshot==="string"?raw.snapshot:undefined});
  if(res.ok)redirect(`/participants?event=${encodeURIComponent(res.eventId)}&notice=roster_edited`);
  redirect(`/participants/edit?registration=${encodeURIComponent(registrationId)}&error=${res.error}`);
}

/** 管理者による購入枚数の変更(理由必須)。入金済みの配布前チケットを減らすときは、返金済みとして記録するチェックが必要。 */
export async function editTicketQuantity(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN","EVENT_MANAGER"]);
  const registrationId=String(formData.get("registrationId")??"");
  const res=await changeTicketQuantity({by:"ADMIN",user},{registrationId,target:formData.get("quantity"),reason:formData.get("reason"),refund:formData.get("refund")==="on"});
  if(res.ok)redirect(`/participants/edit?registration=${encodeURIComponent(registrationId)}&notice=quantity_changed&to=${res.after}`);
  redirect(`/participants/edit?registration=${encodeURIComponent(registrationId)}&error=${res.error}`);
}
