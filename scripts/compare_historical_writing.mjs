import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
const root=resolve(import.meta.dirname,'..'),sourceRoot=resolve(root,'work/version-audit-20261120');
const corpusPath=resolve(root,process.argv[2]||'work/data-assets-847d1d18ff434b48be08253c16829b70/corpus.json');
const hash=b=>createHash('sha256').update(b).digest('hex');
const sourceHashes=JSON.parse(await readFile(resolve(sourceRoot,'source-hashes.json'),'utf8'));
async function verify(){for(const version of ['old','current'])for(const [file,expected]of Object.entries(sourceHashes.sources[version]))if(hash(await readFile(resolve(sourceRoot,version,file)))!==expected)throw Error('Frozen source mismatch: '+version+'/'+file);}
await verify();
const raw=await readFile(corpusPath),corpus=JSON.parse(raw),docs=corpus.documents.filter(d=>d.text?.trim()).slice(0,12);
const modules=Object.fromEntries(await Promise.all(['old','current'].map(async v=>[v,await import(pathToFileURL(resolve(sourceRoot,v,'src/writing-evidence.mjs')))])));
const results={old:[],current:[]};
for(let index=0;index<docs.length;index++){
 const doc=docs[index],quote=doc.text.slice(0,180),location='document:'+doc.id+':chars:0-180';
 const source={id:doc.id,version:hash(doc.text),hash:hash(doc.text),text:doc.text,locator:location};
 const evidence={sourceId:doc.id,version:source.version,hash:source.hash,quote,locator:location,sourceLocator:location};
 const valid={claims:[{id:'claim',kind:'literature_result',locations:['p1'],evidence:[evidence]}],numbers:[]};
 const broken=structuredClone(valid);broken.claims[0].evidence[0].hash='controlled-stale-hash';
 for(const version of index%2?['current','old']:['old','current']){
  const start=performance.now();const audit=modules[version].audit(valid,[source]),stale=modules[version].audit(broken,[source]);
  const paragraphs={p1:quote,p2:'untouched'};
  const repaired=modules[version].repair({paragraphs,sourceVersion:source.version,review:{sourceVersion:source.version,issues:[{id:'i',location:'p1',quote,acceptance:'retain exact quote and locator',basis:location}]},edits:[{issueId:'i',location:'p1',text:quote+' [1]'}]});
  let rejected=false;try{modules[version].repair({paragraphs,sourceVersion:source.version,review:{sourceVersion:'wrong',issues:[]},edits:[]});}catch{rejected=true;}
  const elapsed_ms=performance.now()-start;
  results[version].push({document_id:doc.id,source_hash:source.hash,quote_hash:hash(quote),locator:location,elapsed_ms,audit,controlled_stale_audit:stale,repair:{paragraph_hash:hash(repaired.paragraphs.p1),status:repaired.status,untouched:repaired.paragraphs.p2==='untouched'},stale_review_rejected:rejected,
   checks:{valid_source_has_no_issues:audit.issues.length===0,stale_source_detected:stale.issues.some(x=>x.code==='stale_source'),location_retained:stale.affectedLocations.includes('p1'),repair_retains_quote:repaired.paragraphs.p1.startsWith(quote),untouched:repaired.paragraphs.p2==='untouched',stale_review_rejected:rejected}});
 }
}
await verify();
const summary=Object.fromEntries(Object.entries(results).map(([version,rows])=>{const checks=rows.flatMap(r=>Object.values(r.checks)),times=rows.map(r=>r.elapsed_ms).sort((a,b)=>a-b);return [version,{documents:rows.length,checks:checks.length,passed:checks.filter(Boolean).length,p95_local_rule_ms:times[Math.ceil(.95*times.length)-1]}];}));
const report={schema_version:'historical-writing-rules-v1',material_origin:'real_local_literature',corpus_sha256:hash(raw),source_versions:sourceHashes,results,summary,transition:summary.current.passed===summary.old.passed?'UNCHANGED':summary.current.passed>summary.old.passed?'IMPROVED':'REGRESSED',model_calls:0,answer_accuracy:null,semantic_quality:'NEEDS_REVIEW',limits:['12-document bounded prefix smoke test, not full-text semantic review.','Controlled stale evidence and repair inputs are fault-injection cases, not historical generated drafts.','Latency measures local rule calls only; alternating order does not establish stable performance gains.']};
const output=resolve(root,'reports','historical-writing-'+randomUUID());await mkdir(output,{recursive:true});await writeFile(resolve(output,'report.json'),JSON.stringify(report,null,2));console.log(JSON.stringify({report:resolve(output,'report.json'),sha256:hash(JSON.stringify(report,null,2)),summary,transition:report.transition}));
