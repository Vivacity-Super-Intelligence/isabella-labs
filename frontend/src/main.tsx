import ReactDOM from 'react-dom/client';
import { lazy, Suspense } from 'react';
import App from './App';
import WorkspaceBoundary from './WorkspaceBoundary';
import './styles.css';
import './templates.css';
import './refined.css';

const AdminDashboard=lazy(()=>import('./AdminDashboard'));
const admin=/^\/admin\/?$/.test(window.location.pathname);
if(admin){
  const robots=document.createElement('meta');robots.name='robots';robots.content='noindex, nofollow';document.head.append(robots);
}
ReactDOM.createRoot(document.getElementById('root')!).render(<WorkspaceBoundary>{admin?
  <Suspense fallback={<p role="status">Opening the operator console…</p>}><AdminDashboard/></Suspense>:<App/>}</WorkspaceBoundary>);
