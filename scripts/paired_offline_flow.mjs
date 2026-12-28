import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

const [dest, inputFile] = process.argv.slice(2);
const input = JSON.parse(readFileSync(inputFile, 'utf8'));
globalThis.fetch = async () => { throw Error('External networking disabled'); };
const load = name => import(pathToFileURL(join(dest, 'src', name + '.mjs')));
const {makeProject, addEvidence} = await load('core');
const {performStage} = await load('runtime');
const {executeWorkflow} = await load('workflow');
const {makeDocx, makePptx} = await load('artifacts');
const {WRITING_REVIEW_PROMPT} = await load('writing-policy');
const project = makeProject(input.profile);
project.id = 'offline-paired-project';
const calls = [];
const stages = [];
const hash = text => createHash('sha256').update(text).digest('hex');
const save = () => {};
const emit = () => {};
let stage;
const candidates = input.topics.map((object, i) => ({
  id: 'candidate-' + i, title: '哔哩哔哩数据资产' + object + '研究',
  question: '公开披露如何呈现' + object + '？', discipline: input.profile.discipline,
  method: '文档分析', object, mechanism: '比较披露文本', context: '单一企业',
  dataIds: [], keywords: [object], days: null, valueBasis: '受控案例问题', risks: ['材料待核验']
}));

function controlledResponse(messages) {
  const prompt = messages.at(-1).content;
  let request;
  try { request = JSON.parse(prompt); } catch {}
  if (request?.task === 'adaptive-plan') {
    const profile = request.input.sources.find(s => s.id === 'profile').value;
    return ['plan', {schema:1, interpretation:'受控题目解释', question:'如何核对披露口径？',
      fields:[{name:'会计学',status:'candidate',basis:[{sourceId:'profile',quote:profile.title}]}],
      methods:[], contributions:[], unknowns:[], forbiddenConclusions:['不能编造研究结果'],
      directiveMode:'none', decisionReason:'受控样例沿用固定规则', directives:[],
      chapters:request.input.chapters.map(c => ({...c,task:'说明范围',claim:'待核验命题',evidenceIds:[],reasoning:'仅使用给定材料',output:'受控段落'})),
      reviewCriteria:['证据边界'],stopConditions:['缺少证据时暂停']}];
  }
  if (request?.task === 'adaptive-plan-review') {
    return ['plan-review', {approved:true,checks:Object.fromEntries(Object.keys(request.output.checks).map(k=>[k,true])),blockers:[],notes:['受控返回']}];
  }
  if (stage === 'topic' && prompt.includes('candidates')) return ['topic', {candidates}];
  if (prompt.includes(WRITING_REVIEW_PROMPT)) {
    return ['round-review', {summary:'受控审阅回执', issues:[],chapterCoverage:[], expansionPlan:[],globalChecks:[]}];
  }
  const match = prompt.match(/正文目标(\d+)计数单位|连续分段，约(\d+)字/);
  if (match) {
    const n = Number(match[1] || match[2]);
    return ['section', {body:'本段是用于离线链路验证的受控文本'.repeat(n).slice(0,n), task:'说明范围',limitations:[],decisions:[]}];
  }
  if (stage === 'defense' && prompt.includes('slides')) {
    return ['defense', {statement:'受控答辩陈述', slides:[{title:'受控研究边界',bullets:['受控链路核验'],chapter:'结论'}],qa:[]}];
  }
  throw Error('Unrecognized controlled request: ' + prompt.slice(0, 300));
}

async function provider(_url, options) {
  const messages = JSON.parse(options.body).messages;
  const [kind, output] = controlledResponse(messages);
  calls.push({stage, kind, request_sha256:hash(JSON.stringify(messages)), response_sha256:hash(JSON.stringify(output))});
  return Response.json({choices:[{finish_reason:'stop',message:{content:JSON.stringify(output)}}]});
}

const result = {stages, calls, complete:false, external_model_calls:0};
try {
  for (stage of ['topic','references','proposal','draft','revise','integrity','defense']) {
    const started = performance.now();
    const startIndex = calls.length;
    if (stage === 'references') {
      await executeWorkflow({project,stage,options:{query:input.query},credentials:{},save,emit,
        search:async()=>structuredClone(input.references),model:()=>assert.fail(),legacy:()=>assert.fail()});
      addEvidence(project,project.outputs.references.records);
    } else {
      const opts = ['proposal','draft'].includes(stage) ? {totalWords:input.totalWords}
        : stage === 'topic' ? {topicInput:input.topic,topicSeed:input.topicSeed} : {};
      await performStage(project,stage,opts,{key:'fixture-only',base:'https://api.deepseek.com/v1',model:'fixture'},save,emit,provider);
    }
    const output = project.outputs[stage];
    assert.ok(output);
    assert.equal(project.workflow.runs.at(-1).status, 'completed');
    if (stage === 'topic') assert.equal(output.candidates.length, input.topics.length);
    if (stage === 'references') assert.equal(project.evidence.length, input.references.length);
    const process = output.writingProcess;
    if (['proposal','draft'].includes(stage)) {
      assert.equal(process.finalVersion, 'V3');
      assert.equal(process.reviewRounds, 2);
      assert.deepEqual(process.versions.map(v=>v.version), ['V1','V2','V3']);
      assert.equal(output.sections.length, 2);
    }
    const encoded = JSON.stringify(output,null,2);
    writeFileSync(join(dest, stage + '.json'), encoded);
    stages.push({stage,status:'SIMULATED_COMPLETED',duration_ms:performance.now()-started,provider_calls:calls.length-startIndex,output_sha256:hash(encoded),final_version:process?.finalVersion,review_rounds:process?.reviewRounds,business_status:output.status || project.stageStates[stage]?.status});
  }
  writeFileSync(join(dest,'export.docx'), await makeDocx(project,'draft'));
  writeFileSync(join(dest,'export.pptx'), await makePptx(project));
  result.complete = true;
} catch (error) {
  result.error = {stage,code:error.code || error.name,message:error.message};
  process.exitCode = 1;
}
writeFileSync(join(dest,'result.json'), JSON.stringify(result,null,2));
