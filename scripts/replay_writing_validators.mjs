// Replay historical provider responses against frozen copies of the actual validators.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync, mkdirSync} from 'node:fs';
import {basename, dirname, join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const work = join(root,'work');
const old = join(work,'paired-offline-flow/deps/07bacc4705e7d4c3/runs/20261128T122012Z-cbf0721a');
const inputs = join(work,'paired-live-flow-v2');
const hash = data => createHash('sha256').update(data).digest('hex');
const deps = dirname(dirname(old));
const inventory = readFileSync(join(deps,'dependency-files.json'));
assert.equal(hash(inventory),JSON.parse(readFileSync(join(old,'summary.json'))).dependency_inventory_sha256);
for(const [path,expected] of Object.entries(JSON.parse(inventory))) assert.equal(hash(readFileSync(join(deps,'node_modules',path))),expected);
const inputHashes = {};
function readInput(path) {
  const bytes = readFileSync(join(inputs,path));
  inputHashes[path] = hash(bytes);
  return JSON.parse(bytes);
}
function immutable(path, bytes) {
  try { writeFileSync(path,bytes,{flag:'wx'}); }
  catch (error) {
    if(error.code !== 'EEXIST') throw error;
    assert.equal(hash(readFileSync(path)),hash(bytes));
  }
}
function snapshot(source) {
  const files = new Map();
  function collect(name) {
    if(files.has(name)) return;
    const bytes = readFileSync(join(source,name));
    files.set(name,bytes);
    for(const match of bytes.toString().matchAll(/(?:^|\n)(?:import|export)\s+[^'";\n]*?\s*from\s*['"]([^'"]+)['"]/g)) {
      if(['@langchain/langgraph','@langchain/langgraph-checkpoint'].includes(match[1])) continue;
      assert.match(match[1],/^\.\/[\w-]+\.mjs$/);
      collect(basename(match[1]));
    }
  }
  collect('adaptive-writing.mjs');
  collect('topic-quality.mjs');
  const hashes = Object.fromEntries([...files].map(([name,bytes])=>[name,hash(bytes)]).sort());
  const id = hash(JSON.stringify(hashes));
  const dir = join(deps,'validator-snapshots',id);
  mkdirSync(dir,{recursive:true});
  for(const [name,bytes] of files) immutable(join(dir,name),bytes);
  return {id,dir,hashes};
}

const request = readInput('R7/request-002-proposal-writer.json').body;
const proposal = JSON.parse(readInput('R7/call-002-proposal-writer.json').text);
const messages = request.input ?? request.messages;
const input = JSON.parse(messages.find(m=>m.role==='user').content).input;
const project = readInput('R10/project.json');
const topics = JSON.parse(readInput('R10/call-001-topic-writer.json').text).candidates;
assert.deepEqual(project.topic.replayOptions.externalCandidates,topics);
// Controlled input variants probe the validators; they never replace model output.
const controlPlan = structuredClone(proposal);
const quotes = new Map([
  ['结合企业生命周期理论，构建多期超额收益法的数据资产估值模型','构建多期超额收益法的数据资产估值模型'],
  ['提出以数据资产用途为分类标准，设计与现有无形资产核算不同的会计处理','设计与现有无形资产核算不同的会计处理'],
  ['成本法需明确数据资产的生产成本，且贬值因素测算困难','贬值因素测算困难'],
]);
let replaced = 0;
for(const item of [...controlPlan.fields,...controlPlan.methods]) {
  for(const ref of item.basis) {
    if(!quotes.has(ref.quote)) continue;
    const source = input.sources.find(s=>s.id===ref.sourceId);
    ref.quote = quotes.get(ref.quote);
    assert.ok(source.value.text.includes(ref.quote));
    replaced++;
  }
}
assert.equal(replaced,4);
const chapterControl = structuredClone(controlPlan);
assert.ok(chapterControl.chapters[1].evidenceIds.includes('profile'));
chapterControl.chapters[1].evidenceIds = chapterControl.chapters[1].evidenceIds.filter(id=>id!=='profile');
const result = {scope:'stored model outputs; validator replay only',model_calls:0,release_approved:false,dependencies_sha256:hash(inventory),inputHashes,versions:{}};
for(const [label,src] of Object.entries({R7:join(old,'r7/src'),R10:join(old,'r10/src'),working_tree:'E:/AI/codex/writing-site/src'})) {
  const snap = snapshot(src);
  const {validateAdaptivePlan} = await import(pathToFileURL(join(snap.dir,'adaptive-writing.mjs')));
  const {qualityBatch} = await import(pathToFileURL(join(snap.dir,'topic-quality.mjs')));
  function checkPlan(candidate) {
    try { validateAdaptivePlan(structuredClone(candidate),structuredClone(input)); return {accepted:true}; }
    catch(error) {
      if(error.code!=='writing.plan_invalid') throw error;
      return {accepted:false,code:error.code,reason:error.message};
    }
  }
  const plan = checkPlan(proposal);
  const t = await qualityBatch({projectId:project.id,...structuredClone(project.topic.replayOptions)});
  const options = structuredClone(project.topic.replayOptions);
  assert.deepEqual(options.input.methods,['文档分析']);
  for(const item of options.externalCandidates) item.method = options.input.methods[0];
  const control = await qualityBatch({projectId:project.id,...options});
  result.versions[label] = {snapshot:snap.id,files:snap.hashes,plan,
    controlled_inputs:{proposal_quotes_shortened:replaced,after_quote_change:checkPlan(controlPlan),
      after_removing_profile_from_chapter_evidence:checkPlan(chapterControl),topic_accepted:control.batch.candidates.length,topic_submitted:topics.length},
    topic:{submitted:topics.length,accepted:t.batch.candidates.length,rejections:t.qualityRejected}};
}
assert.equal(result.versions.R7.plan.reason,'方案依据不能定位到输入原文');
assert.deepEqual(result.versions.R10.topic.rejections,project.topic.qualityRejected);
assert.equal(result.versions.R10.topic.accepted,0);
for(const version of ['R7','R10']) {
  const control = result.versions[version].controlled_inputs;
  assert.equal(control.after_quote_change.reason,'章节引用未知证据');
  assert.equal(control.after_removing_profile_from_chapter_evidence.accepted,true);
  assert.equal(control.topic_accepted,3);
}
const output = JSON.stringify(result,null,2);
const name = 'writing-validator-replay-'+hash(output).slice(0,16)+'.json';
immutable(join(root,'reports',name),output);
console.log(name);
for(const [v,r] of Object.entries(result.versions)) console.log(v,r.plan,r.topic.accepted+'/'+r.topic.submitted);
