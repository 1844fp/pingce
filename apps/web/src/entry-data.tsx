import {createRoot} from 'react-dom/client';
import {App} from './main';
import {DataEvaluation} from './DataEvaluation';
createRoot(document.getElementById('root')!).render(<App DataView={DataEvaluation}/>);
