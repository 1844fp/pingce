import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, existsSync, writeFileSync, renameSync, mkdirSync, appendFileSync} from 'node:fs';
import {dirname,join} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {localGPT,subscriptionModel} from './paired_local_gpt.mjs';
import {deepseekReview} from './paired_deepseek_review.mjs';

const root=dirname(dirname(fileURLToPath(import.meta.url)));
const [operation,tag,attempt]=process.argv.slice(2);
if(attempt) assert.match(attempt,/^attempt-[2-9][0-9]*$/);
assert.match(tag,/^(baseline|candidate)-[0-9a-f]{16}$/);
assert.ok(['preflight','run'].includes(operation));
const deps=join(root,'work','paired-offline-flow','deps','07bacc4705e7d4c3');
const snapshot=join(deps,'generation-candidates',tag);
const primary=join(root,'work','generation-candidate-acceptance',tag);
const out=attempt?join(primary,attempt):primary;
if(attempt==='attempt-2') assert.equal(readFileSync(join(primary,'run','result.json'),'utf8') && JSON.parse(readFileSync(join(primary,'run','result.json'),'utf8')).calls.length,0,'Earlier attempt may have dispatched a request');
const baseline=join(root,'work','paired-live-flow-v2');
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const encoded=value=>JSON.stringify(value,null,2);
const read=path=>JSON.parse(readFileSync(path,'utf8'));
const pin=(path,hash)=>{
  const bytes=readFileSync(path);
  assert.equal(sha(bytes),hash,'Frozen file changed: '+path);
  return bytes;
};
function immutable(path,bytes) {
  try {writeFileSync(path,bytes,{flag:'wx'});}
  catch (error) {if(error.code!=='EEXIST') throw error; pin(path,sha(bytes));}
}
function save(path,value) {
  writeFileSync(path+'.part',encoded(value));
  renameSync(path+'.part',path);
}
const sourceHash=sha(readFileSync(join(snapshot,'source-files.json')));
assert.ok(tag.endsWith(sourceHash.slice(0,16)));
for(const [p,h] of Object.entries(read(join(snapshot,'source-files.json')))) pin(join(snapshot,p),h);
const offlineSummary=JSON.parse(pin(join(deps,'runs','20261128T122012Z-cbf0721a','summary.json'),'b790c190c4821882a2f43a10e7c6d4a7faddb398e45e2b1935d4fd04aacf12fc'));
const libManifest=JSON.parse(pin(join(deps,'dependency-files.json'),offlineSummary.dependency_inventory_sha256));
for(const [p,h] of Object.entries(libManifest)) pin(join(deps,'node_modules',p),h);
const inputHash='7d4588a8422fdcaff8d93e2575eae8142644ba863de30f2e681c37147fcaa49e';
const inputs=pin(join(baseline,'input.json'),inputHash);
const input=JSON.parse(inputs);
const load=name=>import(pathToFileURL(join(snapshot,'src',name+'.mjs')));
const {performStage}=await load('runtime');
const {makeProject,addEvidence}=await load('core');
const {executeWorkflow}=await load('workflow');
const {makeDocx,makePptx}=await load('artifacts');
const {loadTopicBank}=await load('topic-hybrid');
const bank=await loadTopicBank();
assert.ok(bank);
const stageNames=['topic','references','proposal','draft','revise','integrity','defense'];
const sources=['generation_candidate_flow.mjs','generation_candidate_snapshot.py','paired_local_gpt.mjs','paired_deepseek_review.mjs'];
const scripts=Object.fromEntries(sources.map(f=>[f,sha(readFileSync(join(root,'scripts',f)))]));
const writerModel=read(join(baseline,'preflight.json')).writer_model;
const manifest={tag,sourceHash,inputHash,scripts,stageNames,node:process.version,writerModel,
  reviewer:'deepseek-flash',budget_ledger:'paired-deepseek-review-v1/R10',quality_approval:false};
if(operation==='preflight') {
  const probe=makeProject(input.profile);
  assert.match(probe.id,/^[0-9a-f]{48}$/);
  let route;
  try {
    await performStage(probe,'topic',{topicInput:input.topic,topicSeed:input.topicSeed},{key:'transport-only',model:writerModel,base:'https://api.openai.com/v1'},async()=>{},()=>{},async(url,opts)=>{route={url,model:JSON.parse(opts.body).model};throw Error('Stop before external transmission');});
  } catch(error) {if(!route) throw error;}
  assert.equal(route?.model,writerModel);
  mkdirSync(join(out,'scripts'),{recursive:true});
  immutable(join(out,'input.json'),inputs);
  for(const name of sources) immutable(join(out,'scripts',name),pin(join(root,'scripts',name),scripts[name]));
  immutable(join(out,'preflight.json'),encoded(manifest));
  console.log(JSON.stringify({tag,stageNames,inputHash,model_calls:0,status:'ready'}));
} else {
  assert.ok(tag.startsWith('candidate-'),'Baseline snapshot is read-only preflight evidence');
  assert.deepEqual(read(join(out,'preflight.json')),manifest);
  assert.equal(await subscriptionModel(),writerModel);
  const run=join(out,'run');
  mkdirSync(run); // Atomic entry fence, never resubmit an indeterminate generation.
  const project=makeProject(input.profile);
  assert.match(project.id,/^[0-9a-f]{48}$/,'Native project scope ID');
  const results=[],calls=[];
  const creds={key:'transport-only',base:'https://api.openai.com/v1',model:writerModel};
  const reviewer={key:'transport-only',base:'https://api.deepseek.com/v1',model:manifest.reviewer};
  const log=e=>appendFileSync(join(run,'events.jsonl'),JSON.stringify({at:new Date().toISOString(),...e})+'\n');
  const persist=()=>save(join(run,'project.json'),project);
  let stage;
  async function dispatch(role,messages,maxTokens,phase,route) {
    const id=String(calls.length+1).padStart(3,'0')+'-'+stage+'-'+role;
    const requestId=tag+'-'+id;
    const receipt={id,requestId,version:tag,stage,phase,role,route,maxTokens,
      request_sha256:sha(encoded(messages)),started_at:new Date().toISOString(),status:'started'};
    immutable(join(run,'request-'+id+'.json'),encoded({messages,maxTokens,phase,route}));
    calls.push(receipt);
    const path=join(run,'call-'+id+'.json');
    save(path,receipt);log({type:'call_started',id,stage,role,phase});
    try {
      const fn=role==='writer'?localGPT:deepseekReview;
      const a=await fn(messages,maxTokens,{version:tag,stage,requestId});
      assert.equal(typeof a.text,'string');
      Object.assign(receipt,{status:'returned',usage:a.usage??null,model:a.model,thread_id:a.threadId??null,ended_at:new Date().toISOString()});
      save(path,{...receipt,text:a.text});
      log({type:'call_returned',id,stage,role,usage:receipt.usage});
      return a;
    } catch(error) {
      const failure=error.localGPTFailure;
      Object.assign(receipt,{status:'error_or_uncertain',error:error.message,failure:failure??null,usage:failure?.usage??null,ended_at:new Date().toISOString()});
      save(path,receipt);throw error;
    }
  }
  const localWriter=async({messages,maxTokens,phase})=>{
    const a=await dispatch('writer',messages,maxTokens,phase,'local-codex-handoff');
    return JSON.parse(a.text);
  };
  async function provider(url,opts) {
    const body=JSON.parse(opts.body);
    const isReview=body.model===reviewer.model;
    const responses=url.endsWith('/responses');
    const endpoint=isReview?reviewer:creds;
    assert.equal(body.model,endpoint.model);
    assert.equal(url,endpoint.base+(responses?'/responses':'/chat/completions'));
    const a=await dispatch(isReview?'review':'writer',responses?body.input:body.messages,
      responses?body.max_output_tokens:body.max_tokens,null,url);
    return Response.json(responses?{status:'completed',model:a.model,usage:a.usage,output:[{type:'message',content:[{type:'output_text',text:a.text}]}]}
      :{model:a.model,usage:a.usage,choices:[{finish_reason:'stop',message:{content:a.text}}]});
  }
  const report=(status,extra={})=>save(join(run,'result.json'),{status,tag,stage,stages:results,calls,not_completed:stageNames.filter(s=>!results.some(r=>r.stage===s)),release_approved:false,...extra});
  try {
    persist();
    for(stage of stageNames) {
      const before=calls.length,started=Date.now();
      log({type:'stage_started',stage});
      if(stage==='references') {
        await executeWorkflow({project,stage,options:{query:input.query},credentials:{},save:persist,emit:log,
          search:async query=>{assert.equal(query,input.query);return structuredClone(input.references);},
          model:()=>assert.fail(),legacy:()=>assert.fail()});
        assert.equal(addEvidence(project,project.outputs.references.records),input.references.length);
      } else {
        const opts=stage==='topic'?{topicInput:input.topic,topicSeed:input.topicSeed}:
          ['proposal','draft'].includes(stage)?{totalWords:input.totalWords,instructions:input.instructions}:{};
        await performStage(project,stage,opts,creds,persist,log,provider,undefined,
          {localCodexWriter:localWriter,localReviewer:reviewer,reviewCredentials:reviewer});
      }
      const output=project.outputs[stage];
      assert.ok(output);
      assert.equal(project.workflow.runs.at(-1).status,'completed');
      if(stage==='topic') assert.ok(output.candidates.length,'Business rejected all candidates');
      if(['proposal','draft'].includes(stage)) assert.equal(output.writingProcess?.finalVersion,'V3');
      const data=encoded(output);
      immutable(join(run,stage+'.json'),data);
      results.push({stage,elapsed_ms:Date.now()-started,calls:calls.length-before,business_status:output.status??project.stageStates[stage]?.status,
        internal_gate:output.writingProcess?.qualityGate?.status??null,sha256:sha(data)});
      persist();log({type:'stage_completed',...results.at(-1)});report('running');
    }
    const exports={};
    for(const [name,bytes] of [['draft.docx',await makeDocx(project,'draft')],['defense.pptx',await makePptx(project)]]) {
      immutable(join(run,name),bytes);
      exports[name]={bytes:bytes.length,sha256:sha(bytes)};
    }
    report('workflow_completed',{exports});
  } catch(error) {
    const uncertain=calls.at(-1)?.status==='error_or_uncertain';
    report('blocked',{classification:uncertain?'target_call_error_or_uncertain':'business_validation_or_execution',code:error.code??error.name,error:error.message});
    throw error;
  }
}

