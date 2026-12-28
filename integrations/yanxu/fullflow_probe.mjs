import {pathToFileURL} from 'node:url';
import {readFile,readdir} from 'node:fs/promises';
import {createHash} from 'node:crypto';
const root='E:/AI/codex/writing-site/src/';
globalThis.fetch=async()=>{throw Error('network forbidden');};
async function manifest(){return Object.fromEntries(await Promise.all((await readdir(root)).filter(n=>n.endsWith('.mjs')).sort().map(async n=>[n,createHash('sha256').update(await readFile(root+n)).digest('hex')])));}
const frozen=await manifest();
const {makeProject}=await import(pathToFileURL(root+'core.mjs'));
const {executeWorkflow}=await import(pathToFileURL(root+'workflow.mjs'));
const matrix=[];
for(const stage of ['topic','references','proposal','draft','revise','integrity','defense']){
 const p=makeProject({title:'SYNTHETIC FULLFLOW PROBE'});
 let saves=0,modelAttempts=0,legacyAttempts=0,searchCalls=0,error=null;
 try{await executeWorkflow({project:p,stage,options:stage==='references'?{query:'synthetic probe'}:{},credentials:{},
  save:async()=>{saves++;},emit:()=>{},
  model:async()=>{modelAttempts++;throw Object.assign(Error('model dependency blocked'),{code:'probe.model_disabled'});},
  legacy:async()=>{legacyAttempts++;throw Object.assign(Error('legacy generation not supplied'),{code:'probe.legacy_disabled'});},
  search:async()=>{searchCalls++;return [{title:'SYNTHETIC DIAGNOSTIC RECORD',synthetic:true}];}});
 }catch(e){error={code:e.code||e.name};}
 matrix.push({stage,execution:'actual_workflow_entry',input_origin:'synthetic_fresh_project',
  outcome:error?'BLOCKED':'COMPLETED_OFFLINE',error,model_attempts:modelAttempts,model_calls:0,legacy_attempts:legacyAttempts,search_calls:searchCalls,saves,
  quality_validated:false,sequential_output_reused:false});
}
matrix.push({stage:'export',execution:'NOT_EXECUTED',outcome:'MISSING_ACCEPTED_DRAFT',model_calls:0,quality_validated:false,sequential_output_reused:false});
if(JSON.stringify(frozen)!==JSON.stringify(await manifest()))throw Error('source drift');
console.log(JSON.stringify({schema_version:'writing-fullflow-probe-v1',source_manifest:frozen,matrix,
 gate:'NEEDS_REVIEW',fullflow_complete:false,model_calls:0,
 limitations:['Stage entries tested independently on fresh synthetic projects; not a chained successful thesis workflow.','Search dependency is synthetic; generation dependencies disabled.','No DOCX/PPTX output was exported or accepted.']}));
