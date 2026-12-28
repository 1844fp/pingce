const original=globalThis.fetch;
globalThis.fetch=async(input,init)=>{
 const url=typeof input==='string'?input:input?.url??String(input);
 if(url!=='http://127.0.0.1:8769/v1/events')throw Error('OFFLINE_EXTERNAL_FETCH_DISABLED');
 return original(input,{...init,redirect:'error'});
};
