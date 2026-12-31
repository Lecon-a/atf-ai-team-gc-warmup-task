"use client";

import { type FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { apiRequest } from "@/lib/api";

export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    setError("");
    setBusy(true);
    try {
      const response = await apiRequest<{ message: string }>("/api/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      setMessage(response.message);
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Unable to request a reset.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-white p-6">
      <section aria-labelledby="recovery-heading" className="w-full max-w-md">
        <p className="text-sm font-semibold uppercase tracking-widest text-blue-700">
          Account recovery
        </p>
        <h1 id="recovery-heading" className="mt-3 text-3xl font-bold text-slate-900">
          Forgot your password?
        </h1>
        <p className="mt-2 text-slate-500">
          Enter your account email and we’ll send a one-time reset link if an account exists.
        </p>
        <form onSubmit={submit} className="mt-8 space-y-5">
          <label className="block text-sm font-semibold text-slate-700">
            Email address
            <input
              type="email"
              required
              autoComplete="email"
              maxLength={254}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-100"
            />
          </label>
          {error && (
            <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
            </p>
          )}
          {message && (
            <p role="status" className="rounded-lg bg-blue-50 px-4 py-3 text-sm text-blue-800">
              {message}
            </p>
          )}
          <button
            disabled={busy}
            className="w-full rounded-xl bg-blue-700 px-4 py-3 font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
          >
            {busy ? "Sending…" : "Send reset link"}
          </button>
        </form>
        <p className="mt-7 text-center text-sm text-slate-500">
          <Link className="font-semibold text-blue-700 hover:underline" href="/login">
            Back to sign in
          </Link>
        </p>
      </section>
    </main>
  );
}

export function ResetPasswordForm({ token }: { token: string }) {
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (token) {
      window.history.replaceState(window.history.state, "", window.location.pathname);
    }
  }, [token]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    setError("");
    if (password !== confirmation) {
      setError("The passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      const response = await apiRequest<{ message: string }>("/api/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({ token, password }),
      });
      setMessage(response.message);
      setPassword("");
      setConfirmation("");
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Unable to reset password.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-white p-6">
      <section aria-labelledby="reset-heading" className="w-full max-w-md">
        <p className="text-sm font-semibold uppercase tracking-widest text-blue-700">
          Account recovery
        </p>
        <h1 id="reset-heading" className="mt-3 text-3xl font-bold text-slate-900">
          Choose a new password
        </h1>
        <p className="mt-2 text-slate-500">Reset links expire after 30 minutes and can only be used once.</p>
        {!token ? (
          <p role="alert" className="mt-6 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
            This password reset link is invalid or expired.
          </p>
        ) : (
          <form onSubmit={submit} className="mt-8 space-y-5">
            <label className="block text-sm font-semibold text-slate-700">
              New password
              <input
                type="password"
                required
                minLength={8}
                maxLength={128}
                autoComplete="new-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-100"
              />
            </label>
            <label className="block text-sm font-semibold text-slate-700">
              Confirm new password
              <input
                type="password"
                required
                minLength={8}
                maxLength={128}
                autoComplete="new-password"
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
                className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-100"
              />
            </label>
            {error && (
              <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
                {error}
              </p>
            )}
            {message && (
              <p role="status" className="rounded-lg bg-blue-50 px-4 py-3 text-sm text-blue-800">
                {message}{" "}
                <Link className="font-semibold underline" href="/login">
                  Sign in
                </Link>
              </p>
            )}
            <button
              disabled={busy}
              className="w-full rounded-xl bg-blue-700 px-4 py-3 font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
            >
              {busy ? "Updating…" : "Update password"}
            </button>
          </form>
        )}
        <p className="mt-7 text-center text-sm text-slate-500">
          <Link className="font-semibold text-blue-700 hover:underline" href="/login">
            Back to sign in
          </Link>
        </p>
      </section>
    </main>
  );
}
