import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import Dashboard from './components/layout/Dashboard';
import ModelHub from './pages/ModelHub';
import RunnerControl from './pages/RunnerControl';
import ParameterStudio from './pages/ParameterStudio';
import Playground from './pages/Playground';
import Arena from './pages/Arena';
import Settings from './pages/Settings';
import GGUFHub from './pages/GGUFHub';
import GGUFMetadataInspector from './pages/GGUFMetadataInspector';
import Studio from './pages/Studio';
import Farm from './pages/Farm';

function App() {
  return (
    <BrowserRouter>
      <Dashboard>
        <Routes>
          <Route path="/" element={<ModelHub />} />
          <Route path="/farm" element={<Farm />} />
          <Route path="/runner" element={<RunnerControl />} />
          <Route path="/studio" element={<ParameterStudio />} />
          <Route path="/playground" element={<Playground />} />
          <Route path="/arena" element={<Arena />} />
          <Route path="/quantize" element={<Studio />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/hub" element={<GGUFHub />} />
          <Route path="/inspector" element={<GGUFMetadataInspector />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Dashboard>
    </BrowserRouter>
  );
}

export default App;
