// @trace scaffold
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ApiClient } from './api/client';
import { App } from './App';
import './ui/tokens.css';
import './ui/base.css';

const api = new ApiClient(import.meta.env.VITE_API_URL ?? 'http://localhost:3000');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App api={api} />
  </StrictMode>,
);
