import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
const root='E:/AI/codex/writing-site/';
const sha=value=>createHash('sha256').update(value).digest('hex');
const files=['src/writing-evidence.mjs','src/integrity-tools.mjs','package-lock.json'];
async function manifest(){return Object.fromEntries(await Promise.all(files.map(async f=>[f,sha(await readFile(root+f))])));}
const frozen=await manifest();
const {repair}=await import(pathToFileURL(root+'src/writing-evidence.mjs'));
const {auditRewrite}=await import(pathToFileURL(root+'src/integrity-tools.mjs'));
const source='样本共120人，相关系数为0.25，结果不显著[1]。';
const baseline='样本共120人，相关系数为0.35，结果不显著[1]。';
const paragraphs={p1:baseline,p2:'本段保持不变。'};
const request={paragraphs,sourceVersion:'synthetic-source-v1',review:{sourceVersion:'synthetic-source-v1',issues:[{id:'number',location:'p1',quote:baseline,acceptance:'恢复冻结参考数字0.25',basis:source}]},edits:[{issueId:'number',location:'p1',text:source}]};
const repaired=repair(request);
const candidates={original:baseline,controlled_repair:repaired.paragraphs.p1,number_regression:source.replace('120','130'),citation_regression:source.replace('[1]','[2]')};
const variants=[];
for(const [id,text]of Object.entries(candidates)){
 const result=await auditRewrite({before:source,after:text,terms:['相关系数']});
 variants.push({id,output:text,output_hash:sha(text),accepted:result.accepted,checks:result.protectedChecks,
   semantic_quality:'NEEDS_REVIEW',location:'p1',diff_coverage:result.diffCoverage});
}
const base=new Map(variants[0].checks.map(c=>[c.id,c.passed]));
for(const v of variants){const regressions=v.checks.filter(c=>base.get(c.id)===true&&!c.passed).map(c=>c.id),improvements=v.checks.filter(c=>base.get(c.id)===false&&c.passed).map(c=>c.id);v.comparison={improvements,regressions,transition:regressions.length?'REGRESSED':improvements.length?'IMPROVED':'UNCHANGED'};}
if(JSON.stringify(frozen)!==JSON.stringify(await manifest()))throw Error('source drift during experiment');
console.log(JSON.stringify({schema_version:'writing-quality-experiment-v1',evidence_mode:'real_module_offline',material_origin:'synthetic',model_calls:0,source_manifest:frozen,material_hash:sha(JSON.stringify({source,request})),variants,location_preserved:repaired.paragraphs.p2===paragraphs.p2,semantic_quality:'NEEDS_REVIEW',limits:['Controlled edits test actual protection modules, not model-generated writing improvements.','Rules do not prove full semantic fidelity.']}));
