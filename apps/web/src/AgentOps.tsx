import {useEffect, useState} from 'react';

type Report = {
  status:string;
  stages:{name:string; status:string; elapsed_ms:number; export:string; error_class?:string}[];
  replay?:{rows:{id:string; reason:string; pi:string; events:string[]}[]};
  summary?:Record<string,{matched:number; p95_ms:number}>;
  comparison?:{baseline:number; candidate:number; count:number; regressions:number};
  recommendation?:string;
};
type Entry = {id:string; created:number; body:Report};
type Plan = {tokens:number; changes:number; stages:{version:string; baseline:boolean;
  quotes_only:boolean; candidate:boolean; blocked_unknown:boolean; stable:boolean}[]};
type Subscription = {id:string; model:string; calls:number; tokens:number;
  checks:{version:string; before:number; after:number}[]};
const names:Record<string,string> = {
  planner:'冻结计划', diagnosis:'失败归因', evaluator:'独立评分', repair:'候选修复', optimization:'复核建议',
};

export function AgentOps({api}:{api:(path:string,body?:any)=>Promise<any>}) {
  const [reports,setReports] = useState<Entry[]>([]);
  const [live,setLive] = useState<Subscription>();
  const [plan,setPlan] = useState<Plan>();
  const [selected,setSelected] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [active,setActive] = useState('');
  const [stopping,setStopping] = useState(false);
  async function cancel() {
    try {
      setStopping(true);
      await api('agentops/cancel/'+active,{});
    } catch(e) {
      setStopping(false);
      setError((e as Error).message);
    }
  }
  async function refresh(run=false) {
    setBusy(true);
    try {
      if(run) {
        const id = crypto.randomUUID();
        setActive(id);
        await api('agentops/replay?request_id='+id,{});
      }
      const [latest,history,plans]:[Entry[],Subscription[],Plan[]] = await Promise.all([
        api('agentops/reports'), api('agentops/subscription'), api('agentops/plans')
      ]);
      setPlan(plans[0]);
      setLive(history[0]);
      setReports(latest);
      if(run || !latest.some(r=>r.id===selected)) setSelected(latest[0]?.id ?? '');
      setError('');
    } catch(e) {
      setError((e as Error).message);
    } finally {
      setActive('');
      setStopping(false);
      setBusy(false);
    }
  }
  useEffect(()=>{void refresh()},[]);
  const report = reports.find(r=>r.id===selected)?.body;
  const comparison = report?.comparison;
  return <section className="panel">
    <h2>AgentOps · 写作失败回放</h2>
    {plan && <details open>
      <summary>开题方案 · 双版本复测 · 待人工复核</summary>
      <p>同一份历史答卷，候选调整 {plan.changes} 处。通用规则设计消耗 {plan.tokens.toLocaleString()} Token，本地复测未调用模型。</p>
      <div style={{overflowX:'auto'}}><table>
        <thead><tr><th>校验器</th><th>原答卷</th><th>仅调整引文</th><th>完整候选</th><th>未知编号</th><th>原答卷复测</th></tr></thead>
        <tbody>{plan.stages.map(s=><tr key={s.version}><td>{s.version}</td>
          <td>{s.baseline?'通过':'未通过'}</td><td>{s.quotes_only?'通过':'未通过'}</td>
          <td>{s.candidate?'通过':'未通过'}</td><td>{s.blocked_unknown?'已拦截':'待检查'}</td>
          <td>{s.stable?'一致':'异常'}</td></tr>)}</tbody>
      </table></div>
      <small>结构校验完成后仍需复核引文含义和证据是否充分。</small>
    </details>}
    {live && <details open>
      <summary>最近一次已完成的订阅 GPT 实验 · 待复核</summary>
      <p>{live.model} · {live.calls} 次通用样例推理 · {live.tokens.toLocaleString()} Token</p>
      <p>本机历史选题校验通过数 · {live.checks.map(c=>c.version+' '+c.before+' → '+c.after).join('，')}。两版使用相同的三个选题。</p>
      <small>模型只处理通用样例。业务数据在本机回放，成稿质量未验证。</small>
    </details>}
    <p>离线对照 · 规则归因 · OpenCode 预设响应 · 真实模型调用 0 次 · 仅供复核</p>
    <button disabled={busy} onClick={()=>refresh(true)}>运行离线对照</button>
    <button disabled={busy} onClick={()=>refresh()}>刷新记录</button>
    {active && <button disabled={stopping} onClick={cancel}>{stopping?'等待当前步骤结束':'当前步骤结束后取消'}</button>}
    {busy && <span role="status"> 正在处理…</span>}
    {error && <p role="alert">更新失败，已有记录可能过期。{error}</p>}
    {reports.length>0 && <label>最近 20 次内的记录<select value={selected} onChange={e=>setSelected(e.target.value)}>
      {reports.map(r=><option key={r.id} value={r.id}>{new Date(r.created*1000).toLocaleString()} · {r.body.status}</option>)}
    </select></label>}
    {report && <>
      <details><summary>执行步骤 · {report.status}</summary>
        <ol>{report.stages.map(s=><li key={s.name}>{names[s.name]} · {s.status} {s.error_class} · {s.elapsed_ms} ms · 追踪导出 {s.export}</li>)}</ol>
      </details>
      {report.summary && <table>
        <thead><tr><th>执行方式</th><th>标签一致数</th><th>本次 P95 耗时</th></tr></thead>
        <tbody>{Object.entries(report.summary).map(([name,s])=><tr key={name}><td>{name}</td>
          <td>{s.matched}/{report.replay?.rows.length}</td><td>{s.p95_ms} ms</td></tr>)}</tbody>
      </table>}
      {comparison && <p>合成证据检查 · 基线 {comparison.baseline}/{comparison.count} → 候选 {comparison.candidate}/{comparison.count} · 退化 {comparison.regressions} 项。{report.recommendation}</p>}
      {report.replay?.rows.map(r=><details key={r.id}>
        <summary>{r.id} · {r.pi}</summary><p>{r.reason}</p>
        <p style={{overflowWrap:'anywhere'}}>{r.events.join(' → ')}</p>
      </details>)}
    </>}
  </section>;
}
