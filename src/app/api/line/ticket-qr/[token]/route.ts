import QRCode from "qrcode";
import {db} from "@/server/db";
import {qrTokenSecret,verifyTicketToken} from "@/features/tickets/token";
export const dynamic="force-dynamic";
/** LINEに添付するQRコード画像(PNG)。署名付きのチケットトークンが正しく、チケットがいまも有効(入金済み・取消していない・譲渡で作り直されていない)ときだけ返す。
 *  QRの中身は電子チケットのページと同じ「受付用のURL」で、氏名・連絡先は含まない。 */
export async function GET(_:Request,{params}:{params:Promise<{token:string}>}){
  const {token}=await params;
  const parsed=verifyTicketToken(token,qrTokenSecret());
  if(!parsed)return new Response("not found",{status:404});
  const t=await db.ticket.findUnique({where:{id:parsed.ticketId},select:{qrTokenVersion:true,paymentStatus:true,status:true,claimed:true}});
  if(!t||t.qrTokenVersion!==parsed.version||!t.claimed||t.paymentStatus!=="PAID"||!["ACTIVE","USED"].includes(t.status))return new Response("not found",{status:404});
  const origin=(process.env.NEXT_PUBLIC_APP_URL??"").replace(/\/$/,"");
  const png=await QRCode.toBuffer(`${origin}/checkin?token=${encodeURIComponent(token)}`,{width:600,margin:3,errorCorrectionLevel:"M",color:{dark:"#000000",light:"#ffffff"}});
  return new Response(new Uint8Array(png),{headers:{"Content-Type":"image/png","Cache-Control":"private, max-age=300","X-Robots-Tag":"noindex"}});
}
