import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
// BlockNote base styles (GW 3.8 outline) load FIRST so the app's theme.css
// overrides (imported later, in WorkspacePage) win the cascade.
import '@blocknote/mantine/style.css'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
