// Evaluation-only launcher: original application, isolated storage, no outbound fetch.
import {resolve,relative,isAbsolute} from 'node:path';
import {mkdirSync,writeFileSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));
const storage=resolve(process.argv[2]||'');
const rel=relative(root,storage);
if(!rel||rel.startsWith('..')||isAbsolute(rel))throw Error('Storage must be inside evaluation project');
const port=Number(process.argv[3]);
if(!Number.isInteger(port)||port<1024||port>65535)throw Error('Invalid local test port');
mkdirSync(storage,{recursive:true});
const networkFile=resolve(storage,'network-attempts.json');
let attempts=0;
writeFileSync(networkFile,JSON.stringify({attempts}));
globalThis.fetch=async()=>{
  writeFileSync(networkFile,JSON.stringify({attempts:++attempts}));
  throw Error('Outbound fetch disabled by evaluation launcher');
};
process.env.WRITING_DATA_DIR=storage;
process.env.HOST='127.0.0.1';process.env.PORT=String(port);
await import(pathToFileURL('E:/AI/codex/writing-site/server.mjs'));
