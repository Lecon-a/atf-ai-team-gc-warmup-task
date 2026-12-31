"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiRequest } from "@/lib/api";

type Invitation = {
  listName: string;
  email: string;
  role: "editor" | "viewer";
  expiresAt: string;
};

export default function InvitationForm({ token }: { token: string }) {
  const [loadResult, setLoadResult] = useState<{
    token: string;
    invitation?: Invitation;
    error?: string;
  } | null>(null);
  const [acceptError, setAcceptError] = useState("");
  const [busy, setBusy] = useState(false);
  const [acceptedToken, setAcceptedToken] = useState("");
  const invitationPath = `/accept-invitation?token=${encodeURIComponent(token)}`;
  const currentResult = loadResult?.token === token ? loadResult : null;
  const invitation = currentResult?.invitation ?? null;
  const error =
    acceptError ||
    currentResult?.error ||
    (!token ? "This invitation link is missing its token." : "");
  const loading = Boolean(token) && !currentResult;
  const accepted = Boolean(token) && acceptedToken === token;

  useEffect(() => {
    let cancelled = false;
    if (!token) return;
    window.history.replaceState(window.history.state, "", window.location.pathname);
    void apiRequest<{ invitation: Invitation }>(
      `/api/invitations/${encodeURIComponent(token)}`,
    )
      .then((data) => {
        if (!cancelled) setLoadResult({ token, invitation: data.invitation });
      })
      .catch((loadError: unknown) => {
        if (!cancelled) {
          setLoadResult({
            token,
            error:
              loadError instanceof Error
                ? loadError.message
                : "Unable to load this invitation.",
          });
        }
      })
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function acceptInvitation() {
    setAcceptError("");
    setBusy(true);
    try {
      await apiRequest("/api/invitations/accept", {
        method: "POST",
        body: JSON.stringify({ token }),
      });
      setAcceptedToken(token);
    } catch (acceptError) {
      setAcceptError(
        acceptError instanceof Error
          ? acceptError.message
          : "Unable to accept this invitation.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-slate-50 px-5 py-12">
      <section
        aria-labelledby="invitation-heading"
        className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-7 shadow-sm sm:p-9"
      >
        <p className="text-sm font-semibold uppercase tracking-widest text-blue-700">
          ✓ Donezo
        </p>
        <h1 id="invitation-heading" className="mt-4 text-2xl font-bold text-slate-900">
          List invitation
        </h1>
        {loading ? (
          <p role="status" className="mt-5 text-sm text-slate-500">
            Checking invitation…
          </p>
        ) : invitation ? (
          <>
            <p className="mt-4 text-slate-600">
              <strong className="text-slate-900">{invitation.email}</strong> has been
              invited to access <strong className="text-slate-900">{invitation.listName}</strong>{" "}
              as a <strong className="capitalize text-slate-900">{invitation.role}</strong>.
            </p>
            <p className="mt-2 text-sm text-slate-500">
              This invitation expires{" "}
              {new Date(invitation.expiresAt).toISOString().replace("T", " ").slice(0, 16)} UTC.
            </p>
            {accepted ? (
              <div className="mt-6 space-y-3">
                <p role="status" className="rounded-lg bg-green-50 px-4 py-3 text-sm text-green-800">
                  Invitation accepted. The list is now available in your workspace.
                </p>
                <Link
                  href="/"
                  className="inline-flex rounded-lg bg-blue-700 px-4 py-2.5 text-sm font-semibold text-white"
                >
                  Open workspace
                </Link>
              </div>
            ) : (
              <div className="mt-6 space-y-3">
                {error && (
                  <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
                    {error}
                  </p>
                )}
                <button
                  type="button"
                  onClick={acceptInvitation}
                  disabled={busy}
                  className="w-full rounded-lg bg-blue-700 px-4 py-3 font-semibold text-white disabled:opacity-50"
                >
                  {busy ? "Accepting…" : "Accept invitation"}
                </button>
                <p className="text-center text-sm text-slate-500">
                  Sign in or create an account with the invited email first.{" "}
                  <Link
                    className="font-semibold text-blue-700 hover:underline"
                    href={`/login?next=${encodeURIComponent(invitationPath)}`}
                  >
                    Sign in
                  </Link>
                  {" · "}
                  <Link
                    className="font-semibold text-blue-700 hover:underline"
                    href={`/signup?next=${encodeURIComponent(invitationPath)}`}
                  >
                    Create account
                  </Link>
                </p>
              </div>
            )}
          </>
        ) : (
          <p role="alert" className="mt-5 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
            {error || "This invitation is invalid or has expired."}
          </p>
        )}
        {!invitation && (
          <p className="mt-6 text-sm text-slate-500">
            <Link className="font-semibold text-blue-700 hover:underline" href="/login">
              Sign in
            </Link>{" "}
            to continue.
          </p>
        )}
      </section>
    </main>
  );
}
