import { createRoot } from 'react-dom/client';
import '@xyflow/react/dist/style.css';
import './styles.css';
import { App } from './App';
import { HostBridge } from './bridge';

createRoot(document.getElementById('root')!).render(<App bridge={new HostBridge()} />);
