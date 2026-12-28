export function GatewayEvidence({results}:{results:any[]}){
 const observed=results.filter(result=>result.gateway);
 if(!observed.length)return null;
 return <section className="panel"><h2>网关工具记录</h2><p className="muted">以下记录由本机网关在工具执行时保存。仅覆盖经过网关的调用，其他动作和内容仍须核验。</p>{observed.map(result=><details key={result.case_id+':'+result.repetition}><summary>{result.case_id} · 第 {result.repetition+1} 次 · {result.gateway.events.length} 次调用</summary><p>{result.gateway.complete?'目标已返回，记录已封存':'执行未完整结束，不作为完整证据'}</p><pre>{JSON.stringify(result.gateway,null,2)}</pre></details>)}</section>
}
