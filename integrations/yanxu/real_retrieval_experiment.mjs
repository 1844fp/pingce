import {pathToFileURL} from 'node:url';
globalThis.fetch=async()=>{throw Error('network forbidden');};
const {retrieveProject}=await import(pathToFileURL('E:/AI/codex/writing-site/src/agentic-rag.mjs'));
let text='';for await(const chunk of process.stdin)text+=chunk;
const {documents}=JSON.parse(text);const project={id:'authorized-frozen-corpus',evidence:documents};
const results=[];
for(const doc of documents){
 const hits=await retrieveProject(project,documents.map(d=>d.id),doc.title,5);
 results.push({query:doc.title,expected_title_document_id:doc.id,hits});
}
console.log(JSON.stringify(results));
