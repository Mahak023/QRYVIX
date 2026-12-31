"use client";

import { api } from "@/lib/api";
import type { AuthTokenResponse } from "@/lib/types";
import { Lock, Sparkles, X } from "lucide-react";
import { useState } from "react";

interface AuthModalProps {
  open: boolean;
  theme: "dark" | "light";
  onClose: () => void;
  onAuthenticated: (auth: AuthTokenResponse) => void;
}

export function AuthModal({ open, theme, onClose, onAuthenticated }: AuthModalProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const logoSrc = theme === "light" ? "/qryvix-logo.png" : "/qryvix-logo-dark.png";

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const auth =
        mode === "login"
          ? await api.login(email, password)
          : await api.register(email, password, displayName);
      onAuthenticated(auth);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  }

  async function handleGuest() {
    setLoading(true);
    setError(null);
    try {
      const auth = await api.guest("Portfolio Evaluator");
      onAuthenticated(auth);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start guest session.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      <div className="w-full max-w-md rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-6 shadow-2xl">
        <div className="mb-3 flex items-start justify-between">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-[#ffd21f] px-2.5 py-0.5 text-[11px] font-bold text-[#0d0f12]">
            <Lock className="h-3 w-3" /> Private Workspace
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sign in dialog"
            className="rounded-lg p-1 text-[#9ca3af] hover:bg-[#2a2d3a] hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="mb-4 flex flex-col items-center text-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={logoSrc}
            alt="QRYVIX — Ask. Analyze. Understand."
            data-testid="auth-modal-logo"
            className="mb-2 h-auto w-32 object-contain"
          />
          <h2 id="auth-modal-title" className="text-lg font-bold text-white">
            {mode === "login" ? "Sign in to QRYVIX" : "Create your QRYVIX account"}
          </h2>
          <p className="mt-1 text-xs text-[#9ca3af]">
            AI-Powered Business Intelligence Platform • JWT-isolated chat history
          </p>
        </div>

        <div className="mb-4 grid grid-cols-2 gap-1 rounded-xl bg-[#0d0f12] p-1">
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setError(null);
            }}
            className={`rounded-lg py-2 text-xs font-semibold transition-colors ${
              mode === "login"
                ? "qv-gradient-btn qv-keep-white text-white"
                : "text-[#9ca3af] hover:text-white"
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setError(null);
            }}
            className={`rounded-lg py-2 text-xs font-semibold transition-colors ${
              mode === "register"
                ? "qv-gradient-btn qv-keep-white text-white"
                : "text-[#9ca3af] hover:text-white"
            }`}
          >
            Create Account
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          {mode === "register" && (
            <div>
              <label className="mb-1 block text-xs font-medium text-[#9ca3af]">Display Name</label>
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="e.g. Priya Sharma"
                className="w-full rounded-xl border border-[#2a2d3a] bg-[#0d0f12] px-3 py-2 text-sm text-white placeholder:text-[#6b7280] focus:border-[#6366f1] focus:outline-none"
              />
            </div>
          )}
          <div>
            <label className="mb-1 block text-xs font-medium text-[#9ca3af]">Email</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="analyst@company.com"
              className="w-full rounded-xl border border-[#2a2d3a] bg-[#0d0f12] px-3 py-2 text-sm text-white placeholder:text-[#6b7280] focus:border-[#6366f1] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#9ca3af]">Password</label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Minimum 8 characters"
              className="w-full rounded-xl border border-[#2a2d3a] bg-[#0d0f12] px-3 py-2 text-sm text-white placeholder:text-[#6b7280] focus:border-[#6366f1] focus:outline-none"
            />
          </div>

          {error && (
            <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="qv-gradient-btn qv-keep-white w-full rounded-xl py-2.5 text-sm font-semibold text-white transition-all disabled:opacity-60"
          >
            {loading ? "Working..." : mode === "login" ? "Sign In" : "Create Account"}
          </button>
        </form>

        <div className="my-4 flex items-center gap-3 text-[11px] text-[#6b7280]">
          <div className="h-px flex-1 bg-[#2a2d3a]" />
          OR
          <div className="h-px flex-1 bg-[#2a2d3a]" />
        </div>

        <button
          type="button"
          onClick={handleGuest}
          disabled={loading}
          className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#2a2d3a] bg-[#1e2029] py-2.5 text-xs font-semibold text-[#c7aaff] transition-colors hover:border-[#6366f1]"
        >
          <Sparkles className="h-3.5 w-3.5" />
          Start Isolated Guest Demo
        </button>
      </div>
    </div>
  );
}
