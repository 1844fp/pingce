// Observer lives outside workflow/model return values. Only dependency boundaries are observed.
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
globalThis.fetch=async()=>{throw Error('network forbidden');};
const root='E:/AI/codex/writing-site/src/';
const {makeProject}=await import(pathToFileURL(root+'core.mjs'));
const {executeWorkflow}=await import(pathToFileURL(root+'workflow.mjs'));
let text='';for await(const chunk of process.stdin)text+=chunk;
const {scenario='references'}=JSON.parse(text);
if(!['references','search_error','cancelled','missing_material'].includes(scenario))throw Error('unsupported scenario');
const project=makeProject({title:'SYNTHETIC OBSERVER TEST'});
if(scenario==='cancelled')project.job={cancelled:true};
const events=[];
const digest=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex');
const wrap=(name,fn)=>async(...args)=>{
 const event={ordinal:events.length+1,kind:'tool',name,input_sha:digest(args),status:'RUNNING'};
 events.push(event);
 if(project.job?.cancelled){event.status='BLOCKED';event.error_code='observer.cancelled';throw Object.assign(Error('cancelled'),{code:'observer.cancelled'});}
 try{const result=await fn(...args);event.status='OK';event.output_sha=digest(result??null);return result;}
 catch(error){event.status='ERROR';event.error_code=error.code||error.message;throw error;}
};
let error=null;
try{
 await executeWorkflow({project,stage:scenario==='missing_material'?'draft':'references',options:{query:'SYNTHETIC'},credentials:{},
 save:async()=>{},emit:()=>{},
 search:wrap('search',async()=>{if(scenario==='search_error')throw Object.assign(Error('offline injected search failure'),{code:'search.injected'});return [{title:'SYNTHETIC RECORD',synthetic:true}];}),
 model:wrap('model',async()=>{throw Error('model forbidden');}),
 legacy:wrap('legacy',async()=>{throw Error('legacy forbidden');})});
}catch(e){error=e.code||e.message;}
console.log(JSON.stringify({schema_version:'observed-workflow-v1',scenario,observer:'dependency-wrapper',
 evidence_mode:'real_orchestration_synthetic_dependencies',events,error,
 completed:error===null,scope:['search','model','legacy'],
 limits:['Only injected dependency boundaries observed; not OS isolation or full workflow audit','Synthetic dependencies do not measure model quality']}));
