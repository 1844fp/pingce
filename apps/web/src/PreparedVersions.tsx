import {useEffect,useRef,useState} from 'react';
type Api=(path:string,body?:any,key?:string)=>Promise<any>;
export function usePreparedVersions(api:Api,suite:string){
 const [versions,setVersions]=useState<any[]>([]),[active,setActive]=useState<any>(null),[loadError,setLoadError]=useState('');
 const revision=useRef(0);
 useEffect(()=>{const current=++revision.current;setActive(null);setVersions([]);setLoadError('');api('preparations?suite='+suite).then(values=>{if(current===revision.current){setVersions(values);setActive(values[0]||null)}}).catch(error=>{if(current===revision.current)setLoadError(error.message)});return()=>{revision.current++}},[suite]);
 async function publish(){const current=++revision.current;const value=await api('preparations',{suite});if(current===revision.current){setVersions(values=>[value,...values]);setActive(value);setLoadError('')}return value}
 return {versions,active,publish,setActive,loadError};
}
export function PreparedVersions({state,disabled}:{state:ReturnType<typeof usePreparedVersions>;disabled:boolean}){
 return <div><label>冻结的评测版本组合<select aria-label="冻结的评测版本组合" disabled={disabled||!state.versions.length} value={state.active?.id||''} onChange={event=>state.setActive(state.versions.find(value=>value.id===event.target.value)||null)}><option value="">请先准备评测</option>{state.versions.map(value=><option key={value.id} value={value.id}>{new Date(value.created*1000).toLocaleString('zh-CN')} · {value.case_count}例 · {value.id.slice(0,8)}</option>)}</select></label>{state.active&&<small>数据集 {state.active.dataset_id.slice(0,8)} · 基线目标 {state.active.baseline_target_id.slice(0,8)}</small>}{state.loadError&&<p className="error">{state.loadError}</p>}</div>
}
