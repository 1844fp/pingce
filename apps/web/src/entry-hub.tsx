import {createRoot} from 'react-dom/client';
import {App} from './main';
import {Writing} from './Writing';
import {DataEvaluation} from './DataEvaluation';
createRoot(document.getElementById('root')!).render(<App WritingView={Writing} DataView={DataEvaluation}/>);
