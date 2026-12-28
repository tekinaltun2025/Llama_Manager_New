import { useState } from 'react';
import { authApi } from '@/lib/api';
import { useT } from '@/lib/i18n';

export default function Login({ onDone, error: initialError }) {
  const { t } = useT();
  const [password, setPassword] = useState('');
  const [error, setError] = useState(initialError || '');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await authApi.login(password);
      onDone();
    } catch (err) {
      setError(err.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="app h-screen flex items-center justify-center bg-background">
      <form onSubmit={submit} className="w-full max-w-xs p-6 border rounded-lg bg-card space-y-4">
        <h1 className="text-xl font-bold">{t('auth.title')}</h1>
        <input
          type="password"
          autoFocus
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder={t('auth.password')}
          className="w-full px-3 py-2 border rounded-md bg-background text-sm"
        />
        {error && <p className="text-sm text-danger">{error}</p>}
        <button
          type="submit"
          disabled={busy || !password}
          className="w-full px-4 py-2 border rounded-md text-sm bg-primary text-primary-foreground disabled:opacity-50"
        >
          {t('auth.login')}
        </button>
      </form>
    </div>
  );
}
