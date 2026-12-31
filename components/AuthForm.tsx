"use client";

import { type FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { apiRequest, apiUrl } from "@/lib/api";

type OAuthProvider = "google" | "github";

function internalRedirectPath(value: string) {
  try {
    const decoded = decodeURIComponent(value);
    if (
      !value.startsWith("/") ||
      decoded.startsWith("//") ||
      decoded.includes("\\") ||
      /[\u0000-\u001f]/.test(decoded)
    ) {
      return "/";
    }
    const target = new URL(value, "https://donezo.invalid");
    if (target.origin !== "https://donezo.invalid") return "/";
    return `${target.pathname}${target.search}${target.hash}`;
  } catch {
    return "/";
  }
}

export default function AuthForm({
  mode,
  initialError = "",
  returnTo = "/",
}: {
  mode: "login" | "signup";
  initialError?: string;
  returnTo?: string;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(initialError);
  const [providerError, setProviderError] = useState("");
  const [providers, setProviders] = useState<OAuthProvider[]>([]);
  const [busy, setBusy] = useState(false);
  const router = useRouter();
  const signup = mode === "signup";
  const destination = internalRedirectPath(returnTo);

  useEffect(() => {
    if (window.location.search) {
      window.history.replaceState(window.history.state, "", window.location.pathname);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void apiRequest<{ providers?: string[] }>("/api/auth/providers")
      .then((data) => {
        if (!cancelled && Array.isArray(data.providers)) {
          setProviders(
            data.providers.filter(
              (provider): provider is OAuthProvider =>
                provider === "google" || provider === "github",
            ),
          );
        }
      })
      .catch((providerLoadError: unknown) => {
        if (!cancelled) {
          setProviderError(
            providerLoadError instanceof Error
              ? providerLoadError.message
              : "Unable to load sign-in options.",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      await apiRequest(`/api/auth/${signup ? "signup" : "login"}`, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      router.replace(destination);
      router.refresh();
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  function startOAuth(provider: OAuthProvider) {
    window.location.assign(apiUrl(`/api/auth/oauth/${provider}`));
  }

  return (
    <main className="grid min-h-screen bg-white lg:grid-cols-2">
      <section
        aria-label="About Donezo"
        className="hidden flex-col justify-between bg-[#182b49] p-14 text-white lg:flex"
      >
        <div className="text-2xl font-bold tracking-tight">✓ Donezo</div>
        <div className="max-w-lg">
          <p className="mb-5 text-sm font-semibold uppercase tracking-[.2em] text-blue-200">
            Make room for what matters
          </p>
          <h2 className="text-5xl font-bold leading-tight">
            A little progress each day adds up.
          </h2>
          <p className="mt-6 text-lg text-blue-100">
            Keep your plans clear, your priorities close, and your day moving.
          </p>
        </div>
        <p className="text-sm text-blue-200">Simple tasks. Clear minds.</p>
      </section>

      <section
        aria-labelledby="auth-heading"
        className="flex items-center justify-center px-6 py-12"
      >
        <div className="w-full max-w-md">
          <div className="mb-10 text-2xl font-bold text-[#182b49] lg:hidden">✓ Donezo</div>
          <p className="text-sm font-semibold uppercase tracking-widest text-blue-700">
            Your personal workspace
          </p>
          <h1 id="auth-heading" className="mt-3 text-3xl font-bold text-slate-900">
            {signup ? "Create your account" : "Welcome back"}
          </h1>
          <p className="mt-2 text-slate-500">
            {signup
              ? "Start organising your day in a few seconds."
              : "Sign in to pick up where you left off."}
          </p>

          {error && (
            <p role="alert" className="mt-5 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
            </p>
          )}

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
                placeholder="you@example.com"
              />
            </label>
            <label className="block text-sm font-semibold text-slate-700">
              Password
              <input
                type="password"
                required
                minLength={signup ? 8 : 1}
                maxLength={128}
                autoComplete={signup ? "new-password" : "current-password"}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-100"
                placeholder={signup ? "At least 8 characters" : "Your password"}
              />
              {signup && (
                <span className="mt-1 block text-xs font-normal text-slate-500">
                  Use at least 8 characters.
                </span>
              )}
            </label>
            {!signup && (
              <div className="-mt-3 text-right text-sm">
                <Link className="font-semibold text-blue-700 hover:underline" href="/forgot-password">
                  Forgot password?
                </Link>
              </div>
            )}
            <button
              disabled={busy}
              className="w-full rounded-xl bg-blue-700 px-4 py-3 font-semibold text-white transition hover:bg-blue-800 disabled:opacity-60"
            >
              {busy ? "Please wait…" : signup ? "Create account" : "Sign in"}
            </button>
          </form>

          {providers.length > 0 && (
            <div className="mt-6 space-y-2">
              <p className="text-center text-sm text-slate-500">Or continue with</p>
              {providers.map((provider) => (
                <button
                  key={provider}
                  type="button"
                  onClick={() => startOAuth(provider)}
                  className="w-full rounded-xl border border-slate-200 px-4 py-3 text-sm font-semibold text-slate-700 hover:bg-slate-50"
                >
                  Continue with {provider === "google" ? "Google" : "GitHub"}
                </button>
              ))}
            </div>
          )}
          {providerError && (
            <p role="status" className="mt-4 text-center text-sm text-slate-500">
              {providerError}
            </p>
          )}

          <p className="mt-7 text-center text-sm text-slate-500">
            {signup ? "Already have an account?" : "New to Donezo?"}{" "}
            <Link
              className="font-semibold text-blue-700 hover:underline"
              href={`${signup ? "/login" : "/signup"}${
                destination === "/" ? "" : `?next=${encodeURIComponent(destination)}`
              }`}
            >
              {signup ? "Sign in" : "Create an account"}
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}
