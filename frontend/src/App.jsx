import { useState, useEffect, useRef } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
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
import Login from './pages/Login';
import NotFound from './pages/NotFound';
import { authApi } from '@/lib/api';
import { useT } from '@/lib/i18n';

function App() {
  const { t } = useT();
  const [auth, setAuth] = useState(null); // { required, authenticated, error } | { connecting }
  const retry = useRef(null);

  const check = () =>
    authApi
      .status()
      .then((r) => setAuth(r.data))
      .catch((e) => {
        const code = e.response?.status;
        if (!code || code >= 500) {
          // sunucu yanıt vermiyor: giriş ekranı değil, 2 sn'de bir yeniden dene
          setAuth({ connecting: true });
          clearTimeout(retry.current);
          retry.current = setTimeout(check, 2000);
          return;
        }
        setAuth({ required: true, authenticated: false, error: e.response?.data?.detail || e.response?.data || e.message });
      });

  useEffect(() => {
    check();
    // 401 gelince durumu sunucuya sor: yerel istemci giriş ekranına düşmez
    window.addEventListener('lm:unauthorized', check);
    return () => {
      window.removeEventListener('lm:unauthorized', check);
      clearTimeout(retry.current);
    };
  }, []);

  if (!auth) return null;
  if (auth.connecting)
    return <div className="h-screen flex items-center justify-center bg-background text-muted-foreground">{t('auth.connecting')}</div>;
  if (auth.required && !auth.authenticated) return <Login onDone={check} error={auth.error} />;

  const logout = () => authApi.logout().finally(check);

  return (
    <BrowserRouter>
      <Dashboard authRequired={auth.required} onLogout={logout}>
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
          <Route path="*" element={<NotFound />} />
        </Routes>
      </Dashboard>
    </BrowserRouter>
  );
}

export default App;
