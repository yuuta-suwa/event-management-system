/** LINEに送るQRコードの画像。LINEはHTTPSの画像URLしか受け取れないので、署名付きのチケットトークンから画像を作るURLを渡す。 */
import {issueTicketToken,qrTokenSecret} from "@/features/tickets/token";
export const QR_WITH_TICKET_TYPES=new Set(["TICKET","EVENT_EVE","EVENT_DAY_OF","EVENT_THREE_HOURS"]);
/** チケットのQRを送ってよい状態か: 本人に登録済み・入金済み・有効(受付前)。 */
export function qrDeliverable(t:{claimed:boolean;paymentStatus:string;status:string}|null|undefined){return Boolean(t&&t.claimed&&t.paymentStatus==="PAID"&&t.status==="ACTIVE")}
export function ticketQrImageUrl(ticketId:string,version:number,appUrl=process.env.NEXT_PUBLIC_APP_URL??""){
  if(!/^https:\/\//.test(appUrl))return null; // LINEはhttpsの画像だけ
  return `${appUrl.replace(/\/$/,"")}/api/line/ticket-qr/${issueTicketToken(ticketId,version,qrTokenSecret())}`;
}
