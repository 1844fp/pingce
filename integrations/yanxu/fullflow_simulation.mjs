import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
const base='E:/AI/codex/writing-site/';
globalThis.fetch=async()=>{throw Error('external network disabled');};
const {makeProject,addEvidence}=await import(pathToFileURL(base+'src/core.mjs'));
const {performStage}=await import(pathToFileURL(base+'tests/helpers/trusted-runtime.mjs'));
const {executeWorkflow}=await import(pathToFileURL(base+'src/workflow.mjs'));
const {adaptiveFixture}=await import(pathToFileURL(base+'tests/helpers/adaptive-fixture.mjs'));
const {topicCandidates}=await import(pathToFileURL(base+'tests/helpers/topic-candidates.mjs'));
const {WRITING_REVIEW_PROMPT}=await import(pathToFileURL(base+'src/writing-policy.mjs'));
const {makeDocx,makePptx}=await import(pathToFileURL(base+'src/artifacts.mjs'));
const p=makeProject({title:'流程验证',discipline:'会计学',direction:'企业数据资产',outline:['绪论','结论'],proposal_outline:['背景','方法']});
let calls=0;const stages=[];
const provider=async(url,options)=>{
 calls++;const messages=JSON.parse(options.body).messages,input=messages.at(-1).content;
 let output=adaptiveFixture(messages);
 if(!output&&input.includes('bankEntryId')&&input.includes('candidates'))output={candidates:await topicCandidates(p.profile)};
 if(!output&&input.includes(WRITING_REVIEW_PROMPT))output={summary:'Synthetic controlled review',issues:[],chapterCoverage:[],expansionPlan:[],globalChecks:[]};
 if(!output){const match=input.match(/正文目标(\d+)计数单位/);if(match)output={body:'论'.repeat(Number(match[1])),task:'论证',limitations:[],decisions:[]};}
 if(!output&&input.includes('逐块提取'))output={summary:'受控摘要'};
 if(!output)output={statement:'受控答辩陈述',slides:[{title:'研究边界',bullets:['仅合成验证'],chapter:'结论'}],qa:[]};
 return new Response(JSON.stringify({choices:[{finish_reason:'stop',message:{content:JSON.stringify(output)}}]}),{headers:{'content-type':'application/json'}});
};
for(const stage of ['topic','references','proposal','draft','revise','integrity','defense']){
 const before=calls,start=performance.now(),started_at=new Date().toISOString();try{
 if(stage==='references'){
  await executeWorkflow({project:p,stage,options:{query:'synthetic literature'},credentials:{},save:async()=>{},emit:()=>{},search:async()=>[{title:'SYNTHETIC MATERIAL',text:'研究方法需要与问题匹配。',level:'fulltext',kind:'literature'}],model:async()=>{throw Error('model disabled');},legacy:async()=>{throw Error('legacy disabled');}});
  addEvidence(p,p.outputs.references.records);
 }else await performStage(p,stage,['proposal','draft'].includes(stage)?{totalWords:600}:stage==='topic'?{topicInput:{researchType:'案例',methods:['文档分析']}}:{},{key:'fixture-only',base:'https://api.deepseek.com/v1',model:'fixture'},async()=>{},()=>{},provider);
 if(stage==='topic'&&!p.outputs.topic?.candidates?.length)throw Object.assign(Error('no topic candidates'),{code:'probe.empty_topic'});
 stages.push({stage,status:'SIMULATED_COMPLETED',started_at,ended_at:new Date().toISOString(),duration_ms:performance.now()-start,provider_calls:calls-before,final_version:p.outputs[stage]?.writingProcess?.finalVersion||null});
 }catch(e){stages.push({stage,status:'BLOCKED',error_code:e.code||e.name,started_at,ended_at:new Date().toISOString(),duration_ms:performance.now()-start,provider_calls:calls-before});break;}
}
const exports=[];
for(const [format,create]of [['docx',()=>makeDocx(p,'draft')],['pptx',()=>makePptx(p)]]){
 try{const bytes=await create();exports.push({format,bytes:bytes.length,base64:Buffer.from(bytes).toString('base64'),sha256:createHash('sha256').update(bytes).digest('hex'),status:'GENERATED_IN_MEMORY'});}
 catch(e){exports.push({format,status:'BLOCKED',error_code:e.code||e.name});}
}
console.log(JSON.stringify({schema_version:'writing-fullflow-simulation-v1',stages,exports,provider:'synthetic-schema-provider',external_model_calls:0,simulated_provider_calls:calls,gate:'NEEDS_REVIEW',quality_validated:false,
 draft_hash:createHash('sha256').update(JSON.stringify(p.outputs.draft||null)).digest('hex'),
 fullflow_simulation_complete:stages.length===7&&stages.every(s=>s.status==='SIMULATED_COMPLETED')&&exports.every(e=>e.status==='GENERATED_IN_MEMORY'),
 limits:['Topic generation and search use controlled dependencies; author selection not certified. Export bytes not independently rendered or delivery-approved.','Actual business stage code and three-version generation run; all generated text and reviews are controlled fixtures.']}));
