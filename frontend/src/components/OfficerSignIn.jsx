import React, { useEffect, useRef, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { fetchAuthConfig, fetchCurrentOfficer, loginOfficer } from '../api';
import VantaMark from './VantaMark';

export default function OfficerSignIn({ onSuccess, onBack }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [setupError, setSetupError] = useState('');
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(true);
  const onSuccessRef = useRef(onSuccess);
  onSuccessRef.current = onSuccess;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await fetchCurrentOfficer();
        if (cancelled) return;
        if (me) {
          onSuccessRef.current?.(me);
          return;
        }
        const config = await fetchAuthConfig();
        if (cancelled) return;
        if (config?.setup_error) setSetupError(config.setup_error);
      } catch (err) {
        if (!cancelled) {
          setError(err.message || 'Could not reach the API. Start the backend, then try again.');
        }
      } finally {
        if (!cancelled) setChecking(false);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  const handleLogin = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const result = await loginOfficer(username.trim(), password);
      setPassword('');
      onSuccess?.(result.officer);
    } catch (err) {
      const message = err.message || 'Sign-in failed.';
      setError(message);
      if (/BOOTSTRAP_OFFICER_/.test(message)) setSetupError(message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="landing-root font-sans fixed inset-0 z-[900] overflow-y-auto bg-[#F4F4F5] text-[#09090B]">
      <header className="h-16 border-b border-[#E4E4E7]/80 bg-[#F4F4F5]/85 backdrop-blur-xl">
        <div className="h-full px-6 md:px-8 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <VantaMark size={28} />
            <span className="text-[14px] font-semibold tracking-[-0.02em]">Vanta Protocol</span>
          </div>
          <button
            type="button"
            onClick={onBack}
            className="landing-focus inline-flex items-center gap-1.5 min-h-11 px-3 rounded-md text-[14px] font-medium text-[#52525B] hover:text-[#09090B]"
          >
            <ArrowLeft className="w-4 h-4" strokeWidth={1.5} />
            Back
          </button>
        </div>
      </header>

      <main className="px-4 py-12 sm:py-16 flex justify-center">
        <div
          className="w-full max-w-md rounded-[16px] border border-[#E4E4E7] bg-white p-6 sm:p-8 shadow-[0_20px_40px_-24px_rgba(0,0,0,0.25)]"
          aria-labelledby="officer-signin-title"
        >
          <h1 id="officer-signin-title" className="text-[22px] font-semibold tracking-[-0.03em] text-[#09090B]">
            Officer sign-in
          </h1>
          <p className="mt-2 text-[14px] leading-relaxed text-[#52525B]">
            The control room requires an officer account. You will return there after a successful sign-in.
          </p>

          {setupError && (
            <div className="mt-4 rounded-[10px] border border-[#FECACA] bg-[#FEF2F2] px-3 py-3 text-[13px] leading-relaxed text-[#991B1B]" role="alert">
              {setupError}
            </div>
          )}

          {checking ? (
            <p className="mt-6 text-[14px] text-[#52525B]">Checking session…</p>
          ) : (
            <form onSubmit={handleLogin} className="mt-6 flex flex-col gap-3">
              <label className="text-[13px] font-medium text-[#3F3F46]">
                Username
                <input
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username"
                  autoFocus
                  className="landing-focus mt-1 h-11 w-full rounded-lg border border-[#E4E4E7] bg-white px-3 text-[14px] text-[#09090B]"
                  required
                />
              </label>
              <label className="text-[13px] font-medium text-[#3F3F46]">
                Password
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  className="landing-focus mt-1 h-11 w-full rounded-lg border border-[#E4E4E7] bg-white px-3 text-[14px] text-[#09090B]"
                  required
                />
              </label>
              {error && !setupError && (
                <div className="text-[13px] text-red-600" role="alert">{error}</div>
              )}
              {error && setupError && error !== setupError && (
                <div className="text-[13px] text-red-600" role="alert">{error}</div>
              )}
              <button
                type="submit"
                disabled={busy}
                className="landing-focus mt-1 min-h-11 rounded-lg bg-[#09090B] text-white text-[14px] font-medium hover:bg-[#27272A] disabled:opacity-60 transition"
              >
                {busy ? 'Signing in…' : 'Sign in'}
              </button>
            </form>
          )}
        </div>
      </main>
    </div>
  );
}
