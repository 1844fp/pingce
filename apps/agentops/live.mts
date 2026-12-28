import assert from "node:assert/strict";
import {createHash, randomUUID} from "node:crypto";
import {readFileSync, writeFileSync, mkdtempSync} from "node:fs";
import {join} from "node:path";
import {fileURLToPath, pathToFileURL} from "node:url";
import {Agent} from "@earendil-works/pi-agent-core";
import {createAssistantMessageEventStream} from "@earendil-works/pi-ai";
import {StateGraph, Annotation, START, END} from "@langchain/langgraph";
import {subscriptionModel, subscriptionLimits, localGPT} from "../../scripts/paired_local_gpt.mjs";
import {requestPatch} from "./repair.mts";
import {normalizeMethod} from "./normalization.mts";

const root = fileURLToPath(new URL("../../",import.meta.url));
const dir = mkdtempSync(join(root,"work","agentops-gpt-"));
process.chdir(dir);
process.env.TEMP = process.env.TMP = dir;
const hash = (data:Buffer|string) => createHash("sha256").update(data).digest("hex");
const source = "aae9b9d522d10383d9011d7400a1fd4f8aea3f3294779cc5542f5e8d71df5e8d";
function verified(path:string, digest:string) {
  const bytes = readFileSync(join(root,path));
  assert.equal(hash(bytes), digest);
  return JSON.parse(bytes.toString());
}
const evidence = verified("reports/writing-validator-replay-"+source.slice(0,16)+".json",source);
const project = verified("work/paired-live-flow-v2/R10/project.json",evidence.inputHashes["R10/project.json"]);
const options = project.topic.replayOptions;
// Public toy examples only. The real project and validator outputs stay in local memory.
const observations = [
  "Toy form: expected a single color enum, got a multi-value string",
  "Toy poem: quoted words are missing from the original verse",
  "Toy inventory: a reference points to a nonexistent item ID",
];
const expected = ["method","quote","evidence"];
const id = randomUUID();
const report:any = {id, source, mode:"subscription-gpt", status:"NEEDS_REVIEW", release_approved:false,
  calls:[], events:[], cost:null, frozen:{}, created:new Date().toISOString(),
  model_input:"synthetic-only", validation:"local-frozen-replay"};
for (const name of ["apps/agentops/live.mts","apps/agentops/normalization.mts","apps/agentops/repair.mts","apps/agentops/package-lock.json","scripts/paired_local_gpt.mjs"])
  report.frozen[name] = hash(readFileSync(join(root,name)));
const write = (name:string, data:unknown) => writeFileSync(join(dir,name),JSON.stringify(data,null,2),{flag:"wx"});
const validators = new Map();
for (const label of ["R7","R10"]) {
  const version = evidence.versions[label];
  const base = join(root,"work/paired-offline-flow/deps/07bacc4705e7d4c3/validator-snapshots",version.snapshot);
  for (const [name,digest] of Object.entries(version.files))
    assert.equal(hash(readFileSync(join(base,name))),digest);
  validators.set(label,(await import(pathToFileURL(join(base,"topic-quality.mjs")).href)).qualityBatch);
}
async function evaluate(rule:string) {
  const result:Record<string,number> = {};
  for (const [label,qualityBatch] of validators) {
    const copy = structuredClone(options);
    for (const candidate of copy.externalCandidates) {
      if (rule) candidate.method = normalizeMethod(candidate.method,copy.input.methods,rule);
    }
    const checked = await qualityBatch({projectId:project.id,...copy});
    result[label] = checked.batch.candidates.length;
  }
  return result;
}
const baseline = await evaluate("");
assert.deepEqual(baseline,{R7:0,R10:0});
const details = JSON.stringify({observations, allowed:["green"], submitted:["blue|green","yellow|green"]});
const prompt = "Diagnose these three validation errors in order. Return JSON {labels:[three strings from method, quote, evidence, other], explanation:brief Chinese explanation of the first failure}. Data: "+details;
const validate = (result:any) => {
  assert.deepEqual(result.labels,expected);
  assert.equal(typeof result.explanation,"string");
  assert.ok(result.explanation.length > 0 && result.explanation.length <= 500);
  return result;
};
async function ask(stage:string, content:string) {
  assert.ok(report.calls.length < 3);
  const slot = {stage, requestId:randomUUID(), started:Date.now()};
  report.calls.push(slot);
  write(stage+"-request.json",{...slot,hash:hash(content)});
  const response = await localGPT([{role:"user",content}],1200,
    {stage,version:"candidate-"+source.slice(0,16),requestId:slot.requestId}).catch((error:any)=>{
      report.failure = error.localGPTFailure ?? {category:error.name};
      throw error;
    });
  const receipt = {model:response.model, usage:response.usage, duration_ms:Date.now()-slot.started,
    request_sha256:response.request_sha256, answer_sha256:hash(response.text)};
  Object.assign(slot,receipt);
  write(stage+"-receipt.json",receipt);
  assert.equal(response.model,report.model);
  return JSON.parse(response.text);
}
async function piDiagnosis() {
  let turn = 0;
  let answer:any;
  let seen = false;
  const agent = new Agent({
    initialState:{tools:[{name:"inspect",label:"读取校验约束",description:"Read frozen constraints",
      parameters:{type:"object",properties:{},additionalProperties:false},
      async execute() {
        seen = true;
        return {content:[{type:"text",text:details}],details:{}};
      }}]},
    async streamFn(model,context) {
      assert.ok(++turn <= 2);
      const stream = createAssistantMessageEventStream();
      const first = turn === 1;
      if (first) {
        const plan = {action:observations.length ? "inspect" : "stop"};
        assert.equal(plan.action,"inspect");
      } else {
        assert.ok(seen && context.messages.at(-1)?.role === "toolResult");
        answer = validate(await ask("pi",prompt));
      }
      const reason = first ? "toolUse" : "stop";
      const receipt = report.calls.at(-1)?.usage ?? {input_tokens:0,output_tokens:0,total_tokens:0};
      const message:any = {role:"assistant",api:model.api,provider:"subscription",model:report.model,
        timestamp:Date.now(),stopReason:reason,usage:{input:receipt.input_tokens,output:receipt.output_tokens,
          totalTokens:receipt.total_tokens,cacheRead:receipt.cached_input_tokens??0,cacheWrite:0},
        content:first ? [{type:"toolCall",id:"inspect",name:"inspect",arguments:{}}] : [{type:"text",text:JSON.stringify(answer)}]};
      stream.push({type:"done",reason,message});
      stream.end();
      return stream;
    }
  });
  agent.subscribe(event=>{report.events.push(event.type)});
  await agent.prompt("Inspect validation errors");
  assert.ok(answer && !agent.state.errorMessage);
  return answer;
}
try {
  report.baseline = baseline;
  if (process.argv[2] === "--preflight") {
    console.log(JSON.stringify({baseline,isolatedCheck:await evaluate("unique_allowed_intersection")}));
  } else if (process.argv[2] === "--verify") {
    const priorId = process.argv[3];
    assert.match(priorId,/^[a-f0-9-]{36}$/);
    const prior = JSON.parse(readFileSync(join(root,"reports","agentops-gpt-"+priorId+".json"),"utf8"));
    assert.equal(prior.source,source);
    assert.ok(prior.completed && prior.id === priorId && !prior.release_approved);
    const candidate = await evaluate(prior.patch.rule);
    assert.deepEqual(candidate,prior.candidate);
    assert.deepEqual(baseline,prior.baseline);
    const result = {priorId,baseline,candidate,frozen:report.frozen,model_calls:0,release_approved:false};
    writeFileSync(join(root,"reports","agentops-verify-"+id+".json"),JSON.stringify(result,null,2),{flag:"wx"});
    console.log(JSON.stringify({id,baseline,candidate}));
  } else {
    assert.equal(process.argv[2],"--subscription");
    const limits = await subscriptionLimits();
    assert.equal(limits.ordinaryUsageAllowed,true);
    assert.ok(limits.primary?.usedPercent < 95);
    report.model = await subscriptionModel();
    write("manifest.json",report);
    report.pi = await piDiagnosis();
    const state = Annotation.Root({finding:Annotation<string>()});
    const graph = new StateGraph(state).addNode("diagnose",async()=>({
      finding:JSON.stringify(validate(await ask("langgraph",prompt)))
    })).addEdge(START,"diagnose").addEdge("diagnose",END).compile();
    report.langgraph = JSON.parse((await graph.invoke({finding:""})).finding);
    const patch = await requestPatch("Toy form. Choose a generic rule. Return only JSON {rule:string} with one of unique_allowed_intersection, first_part, last_part, reject_all. Pick the rule that works regardless of order and rejects ambiguity. "+details,
      async task=>JSON.stringify(await ask("opencode",task)));
    assert.deepEqual(patch,{rule:"unique_allowed_intersection"});
    report.patch = patch;
    write("candidate.json",patch);
    report.candidate = await evaluate(patch.rule);
    assert.deepEqual(report.candidate,{R7:3,R10:3});
    report.review = {mode:"local-validator", distinct_examples:3, independent_model_review:false};
    report.total_tokens = report.calls.reduce((n:number,c:any)=>n+c.usage.total_tokens,0);
    report.completed = true;
  }
} catch(error:any) {
  report.status = "ERROR";
  report.error = report.failure?.category ?? error.localGPTFailure?.category ?? error.name;
  report.completed = false;
  process.exitCode = 1;
} finally {
  if (process.argv[2] === "--subscription") {
    writeFileSync(join(root,"reports","agentops-gpt-"+id+".json"),JSON.stringify(report,null,2),{flag:"wx"});
    console.log(JSON.stringify({id,dir,status:report.status,calls:report.calls.length,token:report.total_tokens,error:report.error,completed:report.completed}));
  }
}
