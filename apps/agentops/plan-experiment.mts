import assert from "node:assert/strict";
import {createHash,randomUUID} from "node:crypto";
import {mkdtempSync,readFileSync,writeFileSync} from "node:fs";
import {join} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {localGPT,subscriptionLimits,subscriptionModel} from "../../scripts/paired_local_gpt.mjs";
import {requestPatch} from "./repair.mts";
import {repairPlan,validatePolicy} from "./plan-repair.mts";

const root = fileURLToPath(new URL("../../",import.meta.url));
const hash = (bytes:Buffer|string)=>createHash("sha256").update(bytes).digest("hex");
const source = "aae9b9d522d10383d9011d7400a1fd4f8aea3f3294779cc5542f5e8d71df5e8d";
const id = randomUUID();
const work = mkdtempSync(join(root,"work","writing-plan-"));
process.chdir(work);
process.env.TMP = process.env.TEMP = work;
const save = (name:string,data:unknown)=>writeFileSync(join(work,name),JSON.stringify(data,null,2),{flag:"wx"});
const checked = (file:string,digest:string)=>{
  const bytes = readFileSync(file);
  assert.equal(hash(bytes),digest);
  return bytes;
};
const evidence = JSON.parse(checked(join(root,"reports","writing-validator-replay-"+source.slice(0,16)+".json"),source).toString());
const load = (file:string)=>JSON.parse(checked(join(root,"work/paired-live-flow-v2",file),evidence.inputHashes[file]).toString());
const body = load("R7/request-002-proposal-writer.json").body;
const input = JSON.parse((body.input??body.messages).find((m:any)=>m.role==="user").content).input;
const original = JSON.parse(load("R7/call-002-proposal-writer.json").text);
const mode = process.argv[2];
assert.ok(["--preflight","--subscription","--verify"].includes(mode));
const report:any = {id,source,mode,model_calls:0,release_approved:false,status:"NEEDS_REVIEW",
  created:new Date().toISOString(),versions:{},frozen:{},model_input:"generic-only"};
for (const file of ["plan-experiment.mts","plan-repair.mts","repair.mts","package-lock.json","../../scripts/paired_local_gpt.mjs"])
  report.frozen[file] = hash(readFileSync(new URL(file,import.meta.url)));
const validators = new Map();
for (const label of ["R7","R10"]) {
  const version = evidence.versions[label];
  const base = join(root,"work/paired-offline-flow/deps/07bacc4705e7d4c3/validator-snapshots",version.snapshot);
  for (const [name,digest] of Object.entries(version.files)) checked(join(base,name),String(digest));
  const {validateAdaptivePlan} = await import(pathToFileURL(join(base,"adaptive-writing.mjs")).href);
  validators.set(label,(value:any)=>{
    try {
      validateAdaptivePlan(structuredClone(value),structuredClone(input));
      return "accepted";
    } catch (error:any) {
      if (error.code!=="writing.plan_invalid") throw error;
      return error.message;
    }
  });
}
const task = "Design a conservative string cleanup policy for a fictional recipe catalog. Return JSON only: minimum (integer 10 to 16), coverage (fraction 0.50 to 0.75), requireUnique (true), dropMetadataOnly (true). Choose thresholds to retain a single exact contiguous phrase from a longer noisy label. Prefer recall within these constraints. Non-item tags may be removed only when valid item IDs remain.";
save("freeze.json",report);
try {
  let policy = {minimum:10,coverage:0.5,requireUnique:true,dropMetadataOnly:true};
  if (mode==="--subscription") {
    const limits = await subscriptionLimits();
    assert.ok(limits.ordinaryUsageAllowed && limits.primary?.usedPercent < 95);
    report.model = await subscriptionModel();
    policy = await requestPatch(task,async prompt=>{
      assert.equal(prompt,task);
      assert.equal(report.model_calls,0);
      report.model_calls++;
      const answer = await localGPT([{role:"user",content:task}],600,
        {stage:"catalog-policy",version:"candidate-"+hash(task).slice(0,16),requestId:id});
      report.receipt = {model:answer.model,usage:answer.usage,request_sha256:answer.request_sha256,answer_sha256:hash(answer.text)};
      assert.equal(answer.model,report.model);
      return answer.text;
    });
  } else if (mode==="--verify") {
    const prior = process.argv[3];
    assert.match(prior,/^[a-f0-9-]{36}$/);
    const record = JSON.parse(readFileSync(join(root,"reports","writing-plan-"+prior+".json"),"utf8"));
    assert.ok(record.id===prior && record.source===source && record.completed && record.mode==="--subscription");
    report.prior = prior;
    policy = record.policy;
  }
  validatePolicy(policy);
  report.policy = policy;
  save("candidate-policy.json",policy);
  const {quotesOnly,plan,changes} = repairPlan(original,input,policy);
  report.changes = changes;
  report.candidate_sha256 = hash(JSON.stringify(plan));
  for (const [version,check] of validators) {
    const negative = structuredClone(plan);
    negative.chapters[0].evidenceIds.push("evidence:unlisted");
    const outcomes = {baseline:check(original),quotes_only:check(quotesOnly),candidate:check(plan),
      unknown_id:check(negative),baseline_again:check(original)};
    report.versions[version] = outcomes;
    assert.equal(outcomes.baseline,evidence.versions[version].plan.reason);
    assert.equal(outcomes.baseline_again,outcomes.baseline);
    assert.notEqual(outcomes.unknown_id,"accepted");
  }
  report.completed = true;
} catch(error:any) {
  report.status = "ERROR";
  report.error = error.localGPTFailure?.category ?? error.name;
  process.exitCode = 1;
} finally {
  writeFileSync(join(root,"reports","writing-plan-"+id+".json"),JSON.stringify(report,null,2),{flag:"wx"});
  console.log(JSON.stringify({id,status:report.status,policy:report.policy,count:report.changes?.length,
    versions:report.versions,error:report.error,usage:report.receipt?.usage?.total_tokens}));
}
