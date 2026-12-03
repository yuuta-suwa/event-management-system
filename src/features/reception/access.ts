import {redirect} from "next/navigation";
import type {UserRole} from "@prisma/client";
import {db} from "@/server/db";
import {isLocalDemo,requireUser} from "@/server/authz";
import {isReceptionOnlyRole,RECEPTION_HOME} from "./domain";

export async function isReceptionOnly(user:{id:string;role:string}){
  if(user.role!=="RECEPTION_STAFF"||isLocalDemo())return false;
  const roles=await db.eventRoleAssignment.count({where:{userId:user.id,active:true}});
  return isReceptionOnlyRole(user.role,roles);
}
/** 受付以外の業務の画面の入口。受付だけを担当する人は、受付画面へ案内する。 */
export async function requireBackOffice(roles?:readonly UserRole[]){
  const user=await requireUser(roles);
  if(await isReceptionOnly(user))redirect(RECEPTION_HOME);
  return user;
}
