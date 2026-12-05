/** チケット購入枚数の変更(純粋なルール)。DBは触らない。
 *  考え方: 購入者(まとめ買いをした人)は、自分の「有効な枚数」を増減できる。
 *  - 増やす: 配布前(未配布)・未入金のチケットが追加される。
 *  - 減らす: 配布前のチケットだけが対象。すでに他の人へ配布した分は、受け取った人がキャンセルする。
 *  - 入金済みの配布前チケットは、本人は減らせない。管理者だけが「返金済み」として記録して減らせる。 */
export const MAX_QUANTITY_SELF=10;
export const MAX_QUANTITY_ADMIN=50;
export type ChangedBy="PARTICIPANT"|"ADMIN";
export type QtyTicket={id:string;claimed:boolean;status:string;paymentStatus:string;createdAt:Date};
export type QuantityError="invalid_quantity"|"too_many"|"no_change"|"below_distributed"|"paid_unclaimed"|"needs_refund";
export type RemoveItem={id:string;paid:boolean};
export type QuantityPlan={ok:true;kind:"ADD";count:number}|{ok:true;kind:"REMOVE";remove:RemoveItem[]}|{ok:false;error:QuantityError};

const DEAD=new Set(["CANCELLED","EXPIRED"]);
export const isActiveTicket=(t:Pick<QtyTicket,"status">)=>!DEAD.has(t.status);
const isPaid=(t:Pick<QtyTicket,"paymentStatus">)=>t.paymentStatus==="PAID";

export type QuantitySummary={active:number;claimedActive:number;unclaimed:number;unclaimedUnpaid:number;unclaimedPaid:number};
/** 購入分(注文)の内訳。active=有効なチケット(取消・期限切れを除く)、claimedActive=誰かに登録済み(本人分と配布済み分)。 */
export function summarizeQuantity(tickets:QtyTicket[]):QuantitySummary{
  const act=tickets.filter(isActiveTicket);
  const un=act.filter(t=>!t.claimed);
  return {active:act.length,claimedActive:act.length-un.length,unclaimed:un.length,unclaimedUnpaid:un.filter(t=>!isPaid(t)).length,unclaimedPaid:un.filter(isPaid).length};
}
export function maxQuantity(by:ChangedBy){return by==="ADMIN"?MAX_QUANTITY_ADMIN:MAX_QUANTITY_SELF}

/** 目標の枚数(有効なチケットの数)にするための計画を立てる。refund は管理者が「入金済みの配布前チケットを返金済みとして減らす」ことを認めたか。 */
export function planQuantityChange(input:{by:ChangedBy;tickets:QtyTicket[];target:unknown;refund?:boolean}):QuantityPlan{
  const raw=typeof input.target==="number"?String(input.target):typeof input.target==="string"?input.target.normalize("NFKC").trim():"";
  if(!/^\d+$/.test(raw))return {ok:false,error:"invalid_quantity"};
  const target=Number(raw);
  if(!Number.isSafeInteger(target)||target<1)return {ok:false,error:"invalid_quantity"};
  if(target>maxQuantity(input.by))return {ok:false,error:"too_many"};
  const s=summarizeQuantity(input.tickets);
  if(target===s.active)return {ok:false,error:"no_change"};
  if(target>s.active)return {ok:true,kind:"ADD",count:target-s.active};
  const need=s.active-target;
  if(need>s.unclaimed)return {ok:false,error:"below_distributed"};
  // 新しい配布前チケットから順に減らす。未入金を先に、入金済みは最後。
  const pool=input.tickets.filter(t=>isActiveTicket(t)&&!t.claimed).sort((a,b)=>Number(isPaid(a))-Number(isPaid(b))||b.createdAt.getTime()-a.createdAt.getTime());
  const chosen=pool.slice(0,need);
  const paidCount=chosen.filter(isPaid).length;
  if(paidCount>0){
    if(input.by==="PARTICIPANT")return {ok:false,error:"paid_unclaimed"};
    if(!input.refund)return {ok:false,error:"needs_refund"};
  }
  return {ok:true,kind:"REMOVE",remove:chosen.map(t=>({id:t.id,paid:isPaid(t)}))};
}

/** 画面に出す、最小・最大の枚数。最小=すでに誰かに登録済みの枚数(それ以下には減らせない)。 */
export function quantityBounds(s:QuantitySummary,by:ChangedBy){return {min:Math.max(1,s.claimedActive),max:maxQuantity(by)}}

export const QUANTITY_ERROR_MESSAGE:Record<string,string>={
  invalid_quantity:"枚数は1以上の整数で入力してください。",
  too_many:"一度に設定できる枚数の上限を超えています。",
  no_change:"枚数が変わっていません。",
  below_distributed:"すでに他の方へ配布した分は減らせません。減らせるのは、配布前のチケットの分までです。",
  paid_unclaimed:"入金済みのチケットは、ここでは減らせません。主催者にご連絡ください。",
  needs_refund:"入金済みの配布前チケットを減らすには、「返金済みとして記録する」にチェックを入れてください。",
  closed_for_adding:"申込の受付が終了しているため、枚数を増やせません。",
  event_full:"申し訳ありません。満席のため、枚数を増やせません。",
  allocation_full:"この紹介枠の残りが足りません。枚数を減らすか、主催者へお問い合わせください。",
  not_buyer:"購入者ではないため、枚数は変更できません（購入した方が変更します）。",
  checked_in:"受付済みのため、枚数は変更できません。",
  cancelled:"キャンセル済みのため、枚数は変更できません。",
  not_found:"申込が見つかりませんでした。",
  forbidden:"この操作を行う権限がありません。",
  reason_required:"変更の理由を入力してください。",
  reason_too_long:"変更の理由は300文字以内にしてください。",
  conflict:"他の操作と競合しました。もう一度お試しください。",
  invalid_link:"リンクが無効です。",
};
