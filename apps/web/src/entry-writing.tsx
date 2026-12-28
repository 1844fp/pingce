import {createRoot} from 'react-dom/client';
import {App} from './main';
import {Writing} from './Writing';
createRoot(document.getElementById('root')!).render(<App WritingView={Writing}/>);
