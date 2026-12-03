import {describe,expect,it} from "vitest";
import {isReceptionOnlyRole,pickDefaultEvent,receptionSelectionError} from "@/features/reception/domain";
import {isExpiredTransactional} from "@/features/notifications/schedule";
import {qrDeliverable,ticketQrImageUrl} from "@/features/notifications/ticket-qr";
describe("受付係のルール",()=>{
  it("受付係は2名以上。0名(解除)は可、1名は不可",()=>{expect(receptionSelectionError(0)).toBeNull();expect(receptionSelectionError(1)).toBe("too_few");expect(receptionSelectionError(2)).toBeNull();expect(receptionSelectionError(5)).toBeNull()});
  it("受付だけの人は、役割が受付スタッフで、集金担当などの指定がない人",()=>{expect(isReceptionOnlyRole("RECEPTION_STAFF",0)).toBe(true);expect(isReceptionOnlyRole("RECEPTION_STAFF",1)).toBe(false);expect(isReceptionOnlyRole("EVENT_MANAGER",0)).toBe(false);expect(isReceptionOnlyRole("SUPER_ADMIN",0)).toBe(false)});
  it("最初に開くイベントは、今日以降で一番近いもの。なければ一番新しい過去",()=>{
    const now=new Date("2026-12-03T12:00:00+09:00");const e=(d:string)=>({id:d,eventDate:new Date(`${d}T18:00:00+09:00`)});
    expect(pickDefaultEvent([e("2026-01-10"),e("2026-12-03"),e("2026-12-20")],now)?.id).toBe("2026-12-03");
    expect(pickDefaultEvent([e("2026-01-10"),e("2026-12-20")],now)?.id).toBe("2026-12-20");
    expect(pickDefaultEvent([e("2026-01-10"),e("2026-02-10")],now)?.id).toBe("2026-02-10");
    expect(pickDefaultEvent([],now)).toBeUndefined();
  });
});
describe("LINEのQR画像と古い通知の扱い",()=>{
  it("QRを送るのは、本人に登録済み・入金済み・有効なチケットだけ",()=>{
    expect(qrDeliverable({claimed:true,paymentStatus:"PAID",status:"ACTIVE"})).toBe(true);
    for(const t of [{claimed:false,paymentStatus:"PAID",status:"ACTIVE"},{claimed:true,paymentStatus:"UNPAID",status:"ACTIVE"},{claimed:true,paymentStatus:"PAID",status:"CANCELLED"},{claimed:true,paymentStatus:"PAID",status:"USED"}])expect(qrDeliverable(t)).toBe(false);
    expect(qrDeliverable(null)).toBe(false);
  });
  it("LINEの画像はhttpsのURLだけ",()=>{
    process.env.QR_TOKEN_SECRET??="u".repeat(48);
    expect(ticketQrImageUrl("t1",1,"https://x.example")).toMatch(/^https:\/\/x\.example\/api\/line\/ticket-qr\/evt1\./);
    expect(ticketQrImageUrl("t1",1,"http://localhost:3000")).toBeNull();expect(ticketQrImageUrl("t1",1,"")).toBeNull();
  });
  it("申込・入金・チケットの通知は、48時間より古く残ったら送らない。時間指定の案内は別の決まり",()=>{
    const now=new Date("2026-12-03T00:00:00Z");const ago=(h:number)=>new Date(now.getTime()-h*3600000);
    for(const type of ["APPLICATION","PAYMENT_CONFIRMED","TICKET","PAYMENT_REMINDER"]){expect(isExpiredTransactional({type,scheduledAt:ago(49),now})).toBe(true);expect(isExpiredTransactional({type,scheduledAt:ago(47),now})).toBe(false)}
    expect(isExpiredTransactional({type:"EVENT_EVE",scheduledAt:ago(100),now})).toBe(false);
  });
});
