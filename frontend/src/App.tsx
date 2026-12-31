import { lazy } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { LibraryPage } from './workspace/LibraryPage';
import { LazyScreen } from './workspace/LazyScreen';

// The Library is the first screen; the editors and Studio load when opened.
const WorkspacePage = lazy(() =>
  import('./workspace/WorkspacePage').then((m) => ({ default: m.WorkspacePage })));
const StudioPage = lazy(() =>
  import('./studio/StudioPage').then((m) => ({ default: m.StudioPage })));

function App() {
  return (
    <Router>
      <Routes>
        <Route path="/" element={<LibraryPage />} />
        <Route path="/write/:id" element={<LazyScreen fullPage label="The desk"><WorkspacePage /></LazyScreen>} />
        <Route path="/studio" element={<LazyScreen fullPage label="Studio"><StudioPage /></LazyScreen>} />
        {/* Calibration retired — Studio is its home; redirect so no dead route. */}
        <Route path="/calibration" element={<Navigate to="/studio" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Router>
  );
}

export default App;
