"use server";
import {redirect} from "next/navigation";
import {isLocalDemo,requireUser} from "@/server/authz";
import {setReceptionists} from "./service";

export async function saveReceptionists(formData:FormData){
  const user=await requireUser(["SUPER_ADMIN","EVENT_MANAGER"]);
  const eventId=String(formData.get("eventId")??"");
  const back=`/events/${encodeURIComponent(eventId)}/reception`;
  if(isLocalDemo())redirect(`${back}?notice=demo`);
  const res=await setReceptionists(user,{eventId,userIds:formData.getAll("userId").map(String)});
  redirect(res.ok?`${back}?notice=saved&count=${res.count}`:`${back}?error=${res.error}`);
}
