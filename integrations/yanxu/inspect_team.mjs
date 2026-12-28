// Read only the actual role registry and exercise deterministic task assignment.
import {pathToFileURL} from 'node:url';
const {TEAM_AGENTS, assignAgent} = await import(pathToFileURL('E:/AI/codex/writing-site/src/team.mjs').href);
const agents=TEAM_AGENTS.map(a=>({id:a.id,name:a.name,tasks:[...a.actions]}));
for(const assistant of ['outline','reading','advisor','dataset','readiness','expression']){
 const assignment=assignAgent('references',{assistant});
 const agent=agents.find(a=>a.id===assignment.agent);
 if(!agent.tasks.includes(assignment.action))agent.tasks.push(assignment.action);
}
console.log(JSON.stringify({agents}));
