import {describe,expect,it} from "vitest";
import {MAX_QUANTITY_ADMIN,MAX_QUANTITY_SELF,planQuantityChange,quantityBounds,summarizeQuantity,type QtyTicket} from "@/features/tickets/quantity-domain";

let n=0;
const t=(o:Partial<QtyTicket>={}):QtyTicket=>({id:`t${++n}`,claimed:false,status:"PROVISIONAL",paymentStatus:"UNPAID",createdAt:new Date(2026,0,1,0,0,n),...o});
const own=(o:Partial<QtyTicket>={})=>t({claimed:true,...o});

describe("購入枚数の内訳",()=>{
  it("取消・期限切れを除いて数え、登録済みと配布前を分ける",()=>{
    const s=summarizeQuantity([own(),own({status:"CANCELLED"}),t(),t({paymentStatus:"PAID"}),t({status:"EXPIRED"}),t({status:"CANCELLED"})]);
    expect(s).toEqual({active:3,claimedActive:1,unclaimed:2,unclaimedUnpaid:1,unclaimedPaid:1});
  });
  it("減らせる範囲: 最小=登録済みの枚数(最低1)",()=>{
    expect(quantityBounds(summarizeQuantity([own(),own(),t()]),"PARTICIPANT")).toEqual({min:2,max:MAX_QUANTITY_SELF});
    expect(quantityBounds(summarizeQuantity([own()]),"ADMIN")).toEqual({min:1,max:MAX_QUANTITY_ADMIN});
  });
});
describe("枚数を増やす",()=>{
  it("目標との差の枚数だけ追加する",()=>{
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own()],target:"4"})).toEqual({ok:true,kind:"ADD",count:3});
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),t()],target:3})).toEqual({ok:true,kind:"ADD",count:1});
  });
  it("取消されたチケットは数えない(取消済みが2枚あっても、有効な枚数との差で増やす)",()=>{
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),t({status:"CANCELLED"}),t({status:"CANCELLED"})],target:"2"})).toEqual({ok:true,kind:"ADD",count:1});
  });
  it("上限: 本人は10枚、管理者は50枚まで",()=>{
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own()],target:"10"})).toMatchObject({ok:true});
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own()],target:"11"})).toEqual({ok:false,error:"too_many"});
    expect(planQuantityChange({by:"ADMIN",tickets:[own()],target:"50"})).toMatchObject({ok:true});
    expect(planQuantityChange({by:"ADMIN",tickets:[own()],target:"51"})).toEqual({ok:false,error:"too_many"});
  });
});
describe("枚数を減らす",()=>{
  it("配布前のチケットだけが対象。新しいものから、未入金を先に減らす",()=>{
    const a=t({createdAt:new Date(2026,0,1)}),b=t({createdAt:new Date(2026,0,2)}),c=t({createdAt:new Date(2026,0,3)});
    const p=planQuantityChange({by:"PARTICIPANT",tickets:[own(),a,b,c],target:2});
    expect(p).toEqual({ok:true,kind:"REMOVE",remove:[{id:c.id,paid:false},{id:b.id,paid:false}]});
  });
  it("すでに配布した分(登録済み)より少なくはできない",()=>{
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),own(),own(),t()],target:2})).toEqual({ok:false,error:"below_distributed"});
    expect(planQuantityChange({by:"ADMIN",tickets:[own(),own(),t()],target:1})).toEqual({ok:false,error:"below_distributed"});
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),own(),t()],target:2})).toMatchObject({ok:true,kind:"REMOVE"});
  });
  it("入金済みの配布前チケットは、本人は減らせない。ただし未入金の分で足りるなら、未入金から減らす",()=>{
    const paid=t({paymentStatus:"PAID"}),unpaid=t();
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),paid,unpaid],target:2})).toEqual({ok:true,kind:"REMOVE",remove:[{id:unpaid.id,paid:false}]});
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),paid,unpaid],target:1})).toEqual({ok:false,error:"paid_unclaimed"});
  });
  it("管理者は、返金済みとして記録する場合だけ、入金済みの配布前チケットも減らせる",()=>{
    const paid=t({paymentStatus:"PAID"});
    expect(planQuantityChange({by:"ADMIN",tickets:[own(),paid],target:1})).toEqual({ok:false,error:"needs_refund"});
    expect(planQuantityChange({by:"ADMIN",tickets:[own(),paid],target:1,refund:true})).toEqual({ok:true,kind:"REMOVE",remove:[{id:paid.id,paid:true}]});
  });
  it("取消済みの配布前チケットは減らす対象にならない",()=>{
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),t({status:"CANCELLED"})],target:1})).toEqual({ok:false,error:"no_change"});
  });
});
describe("入力チェック",()=>{
  it("整数でない・0以下・空・変更なしは弾く",()=>{
    for(const v of ["","abc","1.5","0","-2","１e2",null,undefined,{}])expect(planQuantityChange({by:"PARTICIPANT",tickets:[own()],target:v})).toEqual({ok:false,error:"invalid_quantity"});
    expect(planQuantityChange({by:"PARTICIPANT",tickets:[own(),t()],target:"2"})).toEqual({ok:false,error:"no_change"});
  });
  it("全角数字も受け付ける",()=>{expect(planQuantityChange({by:"PARTICIPANT",tickets:[own()],target:"３"})).toEqual({ok:true,kind:"ADD",count:2})});
});
