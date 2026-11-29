"use client";

import React, { useState, useEffect } from "react";
import {
  getSystemPromptsConfig,
  saveSystemPromptsConfig,
  type SystemPromptsConfig,
} from "../actions";

export function SystemSpecsTab() {
  const [copiedText, setCopiedText] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveStatus, setSaveStatus] = useState<{ ok: boolean; msg: string } | null>(null);

  const [activePromptTab, setActivePromptTab] = useState<"code" | "mcq" | "explain">("code");
  const [codePrompt, setCodePrompt] = useState("");
  const [mcqPrompt, setMcqPrompt] = useState("");
  const [explainPrompt, setExplainPrompt] = useState("");
  const [overrideClientPrompt, setOverrideClientPrompt] = useState(false);
  const [defaults, setDefaults] = useState<SystemPromptsConfig["defaults"]>({
    code: "",
    mcq: "",
    explain: "",
  });

  useEffect(() => {
    let mounted = true;
    getSystemPromptsConfig()
      .then((cfg) => {
        if (!mounted) return;
        setCodePrompt(cfg.codePrompt);
        setMcqPrompt(cfg.mcqPrompt);
        setExplainPrompt(cfg.explainPrompt);
        setOverrideClientPrompt(cfg.overrideClientPrompt);
        setDefaults(cfg.defaults);
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, []);

  const handleSavePrompts = async () => {
    setSaving(true);
    setSaveStatus(null);
    const res = await saveSystemPromptsConfig({
      codePrompt,
      mcqPrompt,
      explainPrompt,
      overrideClientPrompt,
    });
    setSaving(false);
    if (res.success) {
      setSaveStatus({
        ok: true,
        msg: overrideClientPrompt
          ? "Saved! Server prompts now actively override all TITAN desktop clients."
          : "Saved! Server prompts active for API/Playground & fallback requests.",
      });
      setTimeout(() => setSaveStatus(null), 4000);
    } else {
      setSaveStatus({ ok: false, msg: res.error || "Failed to save system prompts" });
    }
  };

  const handleResetCurrent = () => {
    if (activePromptTab === "code" && defaults.code) setCodePrompt(defaults.code);
    if (activePromptTab === "mcq" && defaults.mcq) setMcqPrompt(defaults.mcq);
    if (activePromptTab === "explain" && defaults.explain) setExplainPrompt(defaults.explain);
  };

  const handleCopy = (text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedText(text);
    setTimeout(() => setCopiedText(null), 1500);
  };

  const currentPromptValue =
    activePromptTab === "code"
      ? codePrompt
      : activePromptTab === "mcq"
      ? mcqPrompt
      : explainPrompt;

  const setCurrentPromptValue = (val: string) => {
    if (activePromptTab === "code") setCodePrompt(val);
    else if (activePromptTab === "mcq") setMcqPrompt(val);
    else setExplainPrompt(val);
  };

  const hotkeys = [
    {
      key: "F5 / ..c",
      title: "Coding Mode Capture",
      desc: "Passively extracts coding problem via MSAA/UIA (or GDI vision fallback), injects {language} system prompt, and prepares clean compilable code.",
      badge: "Code Engine",
    },
    {
      key: "F4 / F8 / ..m",
      title: "MCQ Batch Capture & Solve",
      desc: "Captures 1 to 25+ MCQs on screen, solves all in order through the Brain, queues answers, and snaps cursor to Q1.",
      badge: "Batch Queue",
    },
    {
      key: "F7 / ..n",
      title: "Next MCQ Queue Step",
      desc: "Advances through queued batch answers (Q2 → Q3 → Q4...) and moves cursor to the calibrated option coordinate instantly.",
      badge: "Zero Latency",
    },
    {
      key: "F6 / ..o",
      title: "Calibrate / Human Line Type",
      desc: "In MCQ mode calibrates Option 1–4/5 coordinates; in Code mode types code line-by-line with humanized cadence.",
      badge: "Dual Action",
    },
    {
      key: "F2 / ..v",
      title: "Stealth HUD Overlay Toggle",
      desc: "Shows or hides the WDA_EXCLUDEFROMCAPTURE stealth HUD window without stealing foreground focus.",
      badge: "Display Stealth",
    },
    {
      key: "F9",
      title: "Instant Solution Typing",
      desc: "Streams full clean source code buffer with automatic indentation preservation.",
      badge: "Rapid",
    },
  ];

  const endpoints = [
    {
      method: "POST",
      path: "/api/bridge/generate",
      desc: "Universal AI Brain Gateway (text + Base64 vision screenshot support) with systemPrompt injection and 8,192 output tokens.",
    },
    {
      method: "POST",
      path: "/api/bridge/stream",
      desc: "Real-time SSE token streaming cascade across Gemini, Groq, Anthropic, NVIDIA NIM, and OpenAI-compatible pools.",
    },
    {
      method: "POST",
      path: "/api/bridge/mcq",
      desc: "Direct structured MCQ solver with confidence scoring and rationale extraction.",
    },
    {
      method: "POST",
      path: "/api/bridge/format",
      desc: "Edge code sanitizer, string-safe comment stripper, and bracket balance verifier.",
    },
    {
      method: "GET",
      path: "/api/admin/stream?mode=poll",
      desc: "Serverless-native Live Radar telemetry feed backed by Supabase across all Vercel Edge/Node isolates.",
    },
    {
      method: "GET",
      path: "/api/admin/health-check",
      desc: "Concurrent latency ping audit across active providers with automatic 429 circuit-breaker management.",
    },
    {
      method: "POST",
      path: "/api/validate",
      desc: "Atomic hardware-bound 8-digit registration key activation and heartbeat verification.",
    },
  ];

  return (
    <div className="space-y-8">
      {/* ── Header ── */}
      <div className="pb-2 border-b border-white/[0.08]">
        <h2 className="text-lg font-semibold tracking-tight text-white flex items-center space-x-2">
          <span className="material-symbols-outlined text-cyan-400 text-[22px]">
            tune
          </span>
          <span>System Prompt Studio & Architecture Specifications</span>
        </h2>
        <p className="text-xs text-[#86868b] mt-0.5">
          Centrally configure AI system instructions for Coding, MCQ, and Explanation modes across Vercel and TITAN desktop clients.
        </p>
      </div>

      {/* ── Live System Prompt Configurator ── */}
      <div className="apple-glass-card rounded-2xl p-5 sm:p-6 border border-white/[0.1] space-y-5">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b border-white/[0.08]">
          <div>
            <div className="flex items-center space-x-2">
              <span className="material-symbols-outlined text-[#0a84ff] text-[20px]">
                psychology
              </span>
              <h3 className="text-sm font-semibold text-white">
                Centralized Brain System Instructions
              </h3>
            </div>
            <p className="text-[11px] text-[#86868b] mt-1">
              Supports dynamic template variables:{" "}
              <code className="px-1.5 py-0.5 rounded bg-white/[0.06] text-cyan-300 font-mono">
                {"{language}"}
              </code>{" "}
              (e.g. Java, Python, C++),{" "}
              <code className="px-1.5 py-0.5 rounded bg-white/[0.06] text-cyan-300 font-mono">
                {"{optRange}"}
              </code>
              , and{" "}
              <code className="px-1.5 py-0.5 rounded bg-white/[0.06] text-cyan-300 font-mono">
                {"{optionsCount}"}
              </code>
              .
            </p>
          </div>

          {/* Override Desktop Client Prompt Switch */}
          <label className="flex items-center space-x-3 px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-white/[0.08] cursor-pointer self-start lg:self-auto">
            <input
              type="checkbox"
              checked={overrideClientPrompt}
              onChange={(e) => setOverrideClientPrompt(e.target.checked)}
              className="sr-only peer"
            />
            <div className="relative w-10 h-5 bg-white/[0.15] rounded-full peer peer-checked:after:translate-x-full after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-[#30d158]" />
            <div>
              <div className="text-xs font-semibold text-white">
                Enforce Server Prompts Over Desktop EXE
              </div>
              <div className="text-[10px] text-[#86868b]">
                {overrideClientPrompt
                  ? "ON: Overrides hardcoded prompts sent by TITAN.exe"
                  : "OFF: Uses TITAN.exe prompt if sent, else server prompt"}
              </div>
            </div>
          </label>
        </div>

        {/* Mode Selector Pills + Reset */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex p-1 rounded-xl bg-white/[0.05] border border-white/[0.08] space-x-1">
            {[
              { id: "code" as const, label: "💻 Code Mode Prompt" },
              { id: "mcq" as const, label: "⚡ MCQ Solver Prompt" },
              { id: "explain" as const, label: "📘 Explain Mode Prompt" },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setActivePromptTab(t.id)}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                  activePromptTab === t.id
                    ? "bg-[#0a84ff] text-white shadow-sm"
                    : "text-[#86868b] hover:text-white"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={handleResetCurrent}
            className="px-3 py-1.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-[11px] font-medium text-[#86868b] hover:text-white transition-colors"
          >
            Reset {activePromptTab.toUpperCase()} to Canonical Default
          </button>
        </div>

        {loading ? (
          <div className="py-10 text-center text-xs text-[#86868b]">
            Loading system prompt configuration from Supabase...
          </div>
        ) : (
          <div className="space-y-4">
            <textarea
              rows={11}
              value={currentPromptValue}
              onChange={(e) => setCurrentPromptValue(e.target.value)}
              placeholder="Enter system instructions for this mode..."
              className="w-full px-4 py-3 rounded-xl bg-black/40 border border-white/[0.1] text-xs font-mono text-[#f5f5f7] placeholder-white/30 focus:outline-none focus:border-[#0a84ff] leading-relaxed"
            />

            {saveStatus && (
              <div
                className={`p-3 rounded-xl text-xs flex items-center space-x-2 border ${
                  saveStatus.ok
                    ? "bg-emerald-500/10 border-emerald-500/25 text-emerald-400"
                    : "bg-red-500/10 border-red-500/25 text-red-400"
                }`}
              >
                <span className="material-symbols-outlined text-[16px]">
                  {saveStatus.ok ? "check_circle" : "error"}
                </span>
                <span>{saveStatus.msg}</span>
              </div>
            )}

            <div className="flex items-center justify-end">
              <button
                type="button"
                onClick={handleSavePrompts}
                disabled={saving}
                className="apple-btn-primary px-5 py-2.5 text-xs font-semibold flex items-center space-x-2 shadow-lg shadow-[#0a84ff]/20 disabled:opacity-50"
              >
                <span className="material-symbols-outlined text-[16px]">
                  {saving ? "progress_activity" : "save"}
                </span>
                <span>{saving ? "Saving to Brain Vault..." : "Save System Prompts Live"}</span>
              </button>
            </div>
          </div>
        )}
      </div>

      {/* ── Hotkeys Grid ── */}
      <div>
        <h3 className="text-xs font-semibold tracking-tight uppercase tracking-wider text-[#86868b] mb-4">
          Hardware Keyboard & Magic Trigger Sequences
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {hotkeys.map((h, i) => (
            <div
              key={i}
              className="apple-glass-card rounded-2xl p-4 flex flex-col justify-between"
            >
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="px-2.5 py-1 rounded-lg bg-white/[0.08] border border-white/[0.12] font-mono text-xs font-bold text-white shadow-sm">
                    {h.key}
                  </span>
                  <span className="text-[10px] uppercase font-semibold text-[#86868b] px-2 py-0.5 rounded-full bg-white/[0.04] border border-white/[0.06]">
                    {h.badge}
                  </span>
                </div>
                <h4 className="text-xs font-semibold text-white mt-2">{h.title}</h4>
                <p className="text-[11px] text-[#86868b] mt-1 leading-relaxed">{h.desc}</p>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* ── Endpoints List ── */}
      <div>
        <h3 className="text-xs font-semibold tracking-tight uppercase tracking-wider text-[#86868b] mb-4">
          Edge Bridge Endpoints
        </h3>
        <div className="space-y-3">
          {endpoints.map((ep, i) => (
            <div
              key={i}
              className="apple-glass-card rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            >
              <div className="space-y-1">
                <div className="flex items-center space-x-2">
                  <span className="px-2 py-0.5 rounded-md bg-[#0a84ff]/15 text-[#0a84ff] border border-[#0a84ff]/25 font-mono text-[10px] font-bold">
                    {ep.method}
                  </span>
                  <span className="font-mono text-xs font-semibold text-white">{ep.path}</span>
                </div>
                <p className="text-[11px] text-[#86868b]">{ep.desc}</p>
              </div>

              <button
                onClick={() => handleCopy(ep.path)}
                className="apple-btn-secondary px-3 py-1.5 text-xs font-medium self-start sm:self-auto flex items-center space-x-1.5"
              >
                <span className="material-symbols-outlined text-[14px]">
                  {copiedText === ep.path ? "check" : "content_copy"}
                </span>
                <span>{copiedText === ep.path ? "Copied" : "Copy Path"}</span>
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
