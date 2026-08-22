import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { LibraryPage } from './workspace/LibraryPage';
import { WorkspacePage } from './workspace/WorkspacePage';
import { StudioPage } from './studio/StudioPage';

function App() {
  return (
    <Router>
      <Routes>
        <Route path="/" element={<LibraryPage />} />
        <Route path="/write/:id" element={<WorkspacePage />} />
        <Route path="/studio" element={<StudioPage />} />
        {/* Calibration retired — Studio is its home; redirect so no dead route. */}
        <Route path="/calibration" element={<Navigate to="/studio" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Router>
  );
}

export default App;
