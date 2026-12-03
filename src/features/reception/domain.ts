/** 受付係: 選定のルールと、受付だけを担当する人の画面の範囲。純粋なルール。 */
export const MIN_RECEPTIONISTS=2;
/** 受付係の選定: 2名以上(0名=未設定に戻すのは可)。1名だけは不可。 */
export function receptionSelectionError(count:number):"too_few"|null{return count>0&&count<MIN_RECEPTIONISTS?"too_few":null}
/** 受付だけを担当する人: 役割が受付スタッフで、集金担当・決裁権者・報告者などの指定がない人。
 *  指定がある受付スタッフは、これまでの業務が止まらないように、従来どおりの画面を使える。 */
export function isReceptionOnlyRole(role:string,activeEventRoles:number){return role==="RECEPTION_STAFF"&&activeEventRoles===0}
export const RECEPTION_HOME="/checkin";
export const RECEPTION_ERROR_MESSAGE:Record<string,string>={
  too_few:`受付係は${MIN_RECEPTIONISTS}名以上選んでください（未設定に戻すときは、全員のチェックを外します）。`,
  bad_staff:"選べない人が含まれています（受付スタッフで、利用中の人だけ選べます）。",
  forbidden:"このイベントの受付係を選べるのは、システム管理者とそのイベントの管理者です。",
  not_found:"イベントが見つかりません。",
};
/** 最初に開くイベント: 今日以降で一番近い開催。なければ一番新しい過去のイベント。(一覧は開催日の古い順) */
export function pickDefaultEvent<T extends {eventDate:Date}>(events:T[],now:Date=new Date()):T|undefined{
  const from=now.getTime()-24*60*60*1000;
  return events.find(e=>e.eventDate.getTime()>=from)??events.at(-1);
}
