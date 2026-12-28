import { defineConfig } from 'vite';
const profile=process.env.VITE_EVAL_PROFILE||'hub';
if(!['hub','writing','data'].includes(profile))throw Error('Unknown site profile');
export default defineConfig({define:{__EVAL_SITE_PROFILE__:JSON.stringify(profile)},plugins:[{name:'independent-entry',transformIndexHtml:{order:'pre',handler:html=>html.replace('/src/main.tsx',`/src/entry-${profile}.tsx`)}}],server:{proxy:{'/api':'http://127.0.0.1:8765'}}});
