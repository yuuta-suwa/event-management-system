"use client";
import {useActionState} from "react";
import {Plus} from "lucide-react";
import {registerStaff,type StaffFormState} from "./account-actions";
import {ROLE_HINT,ROLE_LABEL,STAFF_ROLES} from "./staff-domain";

export function StaffCreateForm(){
  const [state,action,pending]=useActionState<StaffFormState,FormData>(registerStaff,{});
  const v=(k:string)=>state.values?.[k]??"";
  const err=(k:string)=>state.errors?.[k];
  return <form action={action} className="staff-create">
    <div className="form-icon"><Plus/></div>
    <h2>スタッフを追加</h2>
    <p>役割を選んで、初回ログイン用の仮パスワードを設定します。仮パスワードは、本人に別の方法でお伝えください。</p>
    {state.message&&<div className="form-banner" role="alert">{state.message}</div>}
    <label>氏名<input name="name" required maxLength={80} defaultValue={v("name")}/>{err("name")&&<small className="field-error">{err("name")}</small>}</label>
    <label>メールアドレス（ログインID）<input name="email" type="email" required defaultValue={v("email")}/>{err("email")&&<small className="field-error">{err("email")}</small>}</label>
    <label>役割<select name="role" required defaultValue={v("role")||"RECEPTION_STAFF"}>{STAFF_ROLES.map(r=><option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select>{err("role")&&<small className="field-error">{err("role")}</small>}</label>
    <ul className="role-hints">{STAFF_ROLES.map(r=><li key={r}><b>{ROLE_LABEL[r]}</b>：{ROLE_HINT[r]}</li>)}</ul>
    <label>電話番号（任意）<input name="phone" type="tel" maxLength={24} defaultValue={v("phone")}/>{err("phone")&&<small className="field-error">{err("phone")}</small>}</label>
    <label>仮パスワード（12文字以上）<input name="password" type="password" minLength={12} maxLength={128} required autoComplete="new-password"/>{err("password")&&<small className="field-error">{err("password")}</small>}</label>
    <button disabled={pending}>{pending?"登録中…":"スタッフを登録"}</button>
  </form>;
}
