import {pathToFileURL} from 'node:url';
globalThis.fetch=async()=>{throw Error('network forbidden');};
const {retrieveProject}=await import(pathToFileURL('E:/AI/codex/writing-site/src/agentic-rag.mjs'));
let text='';for await(const chunk of process.stdin)text+=chunk;
const input=JSON.parse(text);
const project={id:'isolated-retrieval-experiment',evidence:input.corpus};
const output=[];
for(const task of input.tasks){
 const versions={};
 for(const [version,query] of Object.entries(task.queries))
  versions[version]=await retrieveProject(project,input.corpus.map(x=>x.id),query,input.k);
 output.push({task_id:task.id,versions});
}
console.log(JSON.stringify(output));
