export function lineAccessToken(){const raw=process.env.LINE_MESSAGING_ACCESS_TOKEN;if(!raw)throw new Error("LINE_MESSAGING_ACCESS_TOKEN_NOT_CONFIGURED");return raw.replace(/[^\x20-\x7E]/g,"")}
export type LineMessage={type:"text";text:string}|{type:"image";originalContentUrl:string;previewImageUrl:string};
async function call(path:string,body:unknown){const response=await fetch(`https://api.line.me/v2/bot/message/${path}`,{method:"POST",headers:{Authorization:`Bearer ${lineAccessToken()}`,"Content-Type":"application/json"},body:JSON.stringify(body)});if(!response.ok)throw new Error(`LINE_API_${response.status}:${(await response.text()).slice(0,200)}`)}
/** 複数のメッセージ(本文＋QR画像など。1回の送信で最大5件)をまとめて送る。 */
export async function pushLineMessages(lineUserId:string,messages:LineMessage[]){await call("push",{to:lineUserId,messages:messages.slice(0,5)})}
export async function pushLineMessage(lineUserId:string,message:string){await pushLineMessages(lineUserId,[{type:"text",text:message}])}
export async function replyLineMessage(replyToken:string,message:string){await call("reply",{replyToken,messages:[{type:"text",text:message}]})}
