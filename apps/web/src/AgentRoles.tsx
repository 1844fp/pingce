import {useEffect,useState} from 'react';
export function AgentRoles({api}:{api:(path:string)=>Promise<any>}){
 const [data,setData]=useState<any>(null),[error,setError]=useState('');
 useEffect(()=>{api('agent-roles').then(setData).catch(error=>setError(error.message))},[]);
 return <section className="panel"><h2>评测 Agent 分工</h2><p>写作与数据使用独立接入、独立质量角色，共享主控与证据审查。职责文件已保存在本项目，实际工作由 Codex 会话按任务委派。</p><p className="muted">配置存在不代表后台常驻运行；本页不自动调用模型。新增公共接口与页面由主控统一集成。</p>{error&&<p className="error" role="alert">{error}</p>}{data?.roles.map((role:any)=><article className="target" key={role.id}><b>{role.name}</b><span className="badge neutral">{role.service} · {role.configured?'职责已配置':'配置文件缺失'}</span><p>{role.responsibility}</p><details><summary>职责文件与工作范围</summary><p>{role.role_file}</p><pre>{role.owned_paths.join('\n')}</pre></details></article>)}{data&&<small>{data.schema_version}</small>}</section>
}
