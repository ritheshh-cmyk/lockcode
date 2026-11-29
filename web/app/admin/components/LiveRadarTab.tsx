"use client";

import React, { useState, useEffect, useRef, useCallback } from "react";

interface LiveEvent {
  id: string;
  type: "query" | "error" | "provider_change" | "connected";
  timestamp: string;
  provider?: string;
  model?: string;
  mode?: string;
  reg_key?: string;
  latency_ms?: number;
  tokens?: { prompt: number; completion: number; total: number };
  success?: boolean;
  error?: string;
  message?: string;
  promptPreview?: string;
  responsePreview?: string;
}

const MAX_EVENTS = 100;
const POLL_INTERVAL_MS = 2500;

const modeColor: Record<string, string> = {
  code: "#30d158",
  mcq: "#0a84ff",
  explain: "#bf5af2",
  format: "#ff9f0a",
  raw: "#98989e",
};

const providerIcon: Record<string, string> = {
  groq: "⚡",
  gemini: "✦",
  openai: "◉",
  anthropic: "△",
  deepseek: "◈",
  cerebras: "◎",
  openrouter: "⊕",
  nvidia: "⬢",
  custom: "◌",
};

function playRadarChime() {
  try {
    const AudioContextClass =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioContextClass) return;
    const ctx = new AudioContextClass();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = "sine";
    osc.frequency.setValueAtTime(880, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(1320, ctx.currentTime + 0.08);

    gain.gain.setValueAtTime(0.04, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.12);

    osc.connect(gain);
    gain.connect(ctx.destination);

    osc.start();
    osc.stop(ctx.currentTime + 0.12);
  } catch {
    // Ignore audio permission errors
  }
}

function computeStats(list: LiveEvent[]) {
  let total = 0;
  let success = 0;
  let errors = 0;
  let latSum = 0;
  let latCount = 0;

  for (const ev of list) {
    if (ev.type === "query" || ev.type === "error") {
      total++;
      if (ev.success !== false) success++;
      else errors++;
      if (ev.latency_ms && ev.latency_ms > 0) {
        latSum += ev.latency_ms;
        latCount++;
      }
    }
  }

  return {
    total,
    success,
    errors,
    avgLatency: latCount > 0 ? Math.round(latSum / latCount) : 0,
  };
}

export function LiveRadarTab() {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [queuedEvents, setQueuedEvents] = useState<LiveEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [activeClientsNow, setActiveClientsNow] = useState<number>(0);
  const [soundEnabled, setSoundEnabled] = useState(false);
  const [filterMode, setFilterMode] = useState<string>("all");
  const [isHovered, setIsHovered] = useState(false);
  const [manualPaused, setManualPaused] = useState(false);
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);

  const cursorRef = useRef<string | undefined>(undefined);
  const seenIdsRef = useRef<Set<string>>(new Set());
  const soundRef = useRef(soundEnabled);
  soundRef.current = soundEnabled;

  const isPaused = isHovered || manualPaused;
  const isPausedRef = useRef(isPaused);
  isPausedRef.current = isPaused;

  // Flush queued events whenever unpaused
  useEffect(() => {
    if (!isPaused && queuedEvents.length > 0) {
      setEvents((prev) => [...queuedEvents, ...prev].slice(0, MAX_EVENTS));
      setQueuedEvents([]);
    }
  }, [isPaused, queuedEvents]);

  const pollRadar = useCallback(async (isInitial = false) => {
    try {
      const qs = new URLSearchParams({ mode: "poll" });
      if (!isInitial && cursorRef.current) {
        qs.set("after", cursorRef.current);
      }

      const res = await fetch(`/api/admin/stream?${qs.toString()}`, {
        method: "GET",
        credentials: "include",
        cache: "no-store",
      });

      if (!res.ok) {
        setConnected(false);
        setReconnecting(true);
        return;
      }

      const data = await res.json();
      setConnected(true);
      setReconnecting(false);

      if (data?.presence?.activeNow && Array.isArray(data.presence.activeNow)) {
        setActiveClientsNow(data.presence.activeNow.length);
      }

      const incoming: LiveEvent[] = Array.isArray(data?.events) ? data.events : [];
      const fresh: LiveEvent[] = [];

      for (const ev of incoming) {
        if (!seenIdsRef.current.has(ev.id)) {
          seenIdsRef.current.add(ev.id);
          fresh.push(ev);
        }
      }

      if (fresh.length > 0) {
        // incoming is ordered newest-first from DB
        cursorRef.current = fresh[0].timestamp;

        if (!isInitial && soundRef.current) {
          playRadarChime();
        }

        if (!isInitial && isPausedRef.current) {
          setQueuedEvents((prev) => [...fresh, ...prev].slice(0, MAX_EVENTS));
        } else {
          setEvents((prev) => [...fresh, ...prev].slice(0, MAX_EVENTS));
        }
      } else if (isInitial && !cursorRef.current && data?.serverTime) {
        cursorRef.current = data.serverTime;
      }
    } catch {
      setConnected(false);
      setReconnecting(true);
    }
  }, []);

  useEffect(() => {
    let active = true;
    pollRadar(true);

    const timer = setInterval(() => {
      if (active) {
        pollRadar(false);
      }
    }, POLL_INTERVAL_MS);

    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [pollRadar]);

  const clearEvents = () => {
    setEvents([]);
    setQueuedEvents([]);
    setExpandedEventId(null);
    cursorRef.current = new Date().toISOString();
  };

  const stats = computeStats(events);

  const filteredEvents = events.filter((ev) => {
    if (filterMode === "all") return true;
    if (filterMode === "code") return ev.mode === "code";
    if (filterMode === "mcq") return ev.mode === "mcq";
    if (filterMode === "faults") return ev.success === false;
    return true;
  });

  const formatTime = (ts: string) => {
    return new Date(ts).toLocaleTimeString("en-US", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
      {/* Top Header Bar */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "14px 18px",
          background: "rgba(255,255,255,0.03)",
          backdropFilter: "blur(20px)",
          WebkitBackdropFilter: "blur(20px)",
          borderRadius: "14px",
          border: "1px solid rgba(255,255,255,0.08)",
          flexWrap: "wrap",
          gap: "10px",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <div
            style={{
              width: 10,
              height: 10,
              borderRadius: "50%",
              background: connected ? "#30d158" : reconnecting ? "#ff9f0a" : "#ff453a",
              boxShadow: connected ? "0 0 10px #30d158" : "none",
            }}
          />
          <span
            style={{
              fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', sans-serif",
              fontSize: 14,
              color: "#e5e5ea",
              fontWeight: 600,
            }}
          >
            {connected
              ? "Live Radar — Active (Cross-Instance Sync)"
              : reconnecting
              ? "Syncing with Supabase Telemetry..."
              : "Connecting..."}
          </span>
          <span
            style={{
              fontSize: 11,
              padding: "2px 8px",
              borderRadius: 999,
              background: "rgba(48,209,88,0.12)",
              color: "#30d158",
              border: "1px solid rgba(48,209,88,0.25)",
              fontWeight: 600,
            }}
          >
            {activeClientsNow} active keys (5m)
          </span>
        </div>

        <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
          <button
            onClick={() => setManualPaused((p) => !p)}
            style={{
              background: manualPaused ? "rgba(255,159,10,0.2)" : "rgba(255,255,255,0.06)",
              border: manualPaused
                ? "1px solid rgba(255,159,10,0.4)"
                : "1px solid rgba(255,255,255,0.08)",
              borderRadius: "8px",
              color: manualPaused ? "#ff9f0a" : "#e5e5ea",
              padding: "6px 12px",
              fontSize: 12,
              cursor: "pointer",
              fontWeight: 600,
            }}
          >
            {manualPaused ? "▶ Resume Stream" : "⏸ Pause"}
          </button>

          <button
            onClick={() => setSoundEnabled((prev) => !prev)}
            style={{
              background: soundEnabled ? "rgba(10,132,255,0.2)" : "rgba(255,255,255,0.06)",
              border: soundEnabled
                ? "1px solid rgba(10,132,255,0.4)"
                : "1px solid rgba(255,255,255,0.08)",
              borderRadius: "8px",
              color: soundEnabled ? "#0a84ff" : "#86868b",
              padding: "6px 12px",
              fontSize: 12,
              cursor: "pointer",
              fontWeight: 500,
            }}
            title="Play sound on new incoming query"
          >
            <span>{soundEnabled ? "🔔 Chime: ON" : "🔕 Chime: OFF"}</span>
          </button>

          <button
            onClick={() => pollRadar(false)}
            style={{
              background: "rgba(255,255,255,0.06)",
              border: "1px solid rgba(255,255,255,0.08)",
              borderRadius: "8px",
              color: "#e5e5ea",
              padding: "6px 12px",
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            ↻ Refresh
          </button>

          <button
            onClick={clearEvents}
            style={{
              background: "rgba(255,255,255,0.08)",
              border: "none",
              borderRadius: "8px",
              color: "#98989e",
              padding: "6px 14px",
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            Clear View
          </button>
        </div>
      </div>

      {/* Metric Cards Row */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
          gap: "12px",
        }}
      >
        {[
          { label: "Recent Requests", value: stats.total, color: "#0a84ff" },
          { label: "Successful", value: stats.success, color: "#30d158" },
          { label: "Faults", value: stats.errors, color: "#ff453a" },
          { label: "Rolling Latency", value: `${stats.avgLatency}ms`, color: "#ff9f0a" },
        ].map((s) => (
          <div
            key={s.label}
            style={{
              background: "rgba(255,255,255,0.03)",
              backdropFilter: "blur(20px)",
              WebkitBackdropFilter: "blur(20px)",
              borderRadius: "14px",
              padding: "16px 18px",
              border: "1px solid rgba(255,255,255,0.07)",
              textAlign: "center",
            }}
          >
            <div
              style={{
                fontSize: 24,
                fontWeight: 700,
                color: s.color,
                fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Display', sans-serif",
              }}
            >
              {s.value}
            </div>
            <div
              style={{
                fontSize: 11,
                color: "#8e8e93",
                marginTop: 4,
                textTransform: "uppercase",
                letterSpacing: "0.05em",
                fontWeight: 500,
              }}
            >
              {s.label}
            </div>
          </div>
        ))}
      </div>

      {/* Filter Row */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: "8px",
        }}
      >
        <div
          style={{
            display: "flex",
            gap: "4px",
            padding: "3px",
            borderRadius: "10px",
            background: "rgba(255,255,255,0.04)",
            border: "1px solid rgba(255,255,255,0.08)",
          }}
        >
          {[
            { id: "all", label: "All Events" },
            { id: "code", label: "Code Queries" },
            { id: "mcq", label: "MCQ Queries" },
            { id: "faults", label: "Faults Only" },
          ].map((f) => (
            <button
              key={f.id}
              onClick={() => setFilterMode(f.id)}
              style={{
                background: filterMode === f.id ? "rgba(255,255,255,0.15)" : "transparent",
                color: filterMode === f.id ? "#fff" : "#86868b",
                border: "none",
                borderRadius: "7px",
                padding: "4px 12px",
                fontSize: "11px",
                fontWeight: 600,
                cursor: "pointer",
                transition: "all 0.15s",
              }}
            >
              {f.label}
            </button>
          ))}
        </div>
        <div style={{ fontSize: "11px", color: isPaused ? "#ff9f0a" : "#636366", fontWeight: 500 }}>
          {isPaused
            ? `⏸ Stream paused for inspection${
                queuedEvents.length > 0 ? ` (${queuedEvents.length} new queued)` : ""
              }`
            : "▶ Live syncing across all Vercel Edge/Node instances (2.5s)"}
        </div>
      </div>

      {/* Event Stream Container */}
      <div
        onMouseEnter={() => setIsHovered(true)}
        onMouseLeave={() => setIsHovered(false)}
        style={{
          background: "rgba(10,10,12,0.6)",
          borderRadius: "14px",
          border: "1px solid rgba(255,255,255,0.08)",
          overflow: "hidden",
          maxHeight: "560px",
          display: "flex",
          flexDirection: "column",
        }}
      >
        <div
          style={{
            padding: "10px 16px",
            borderBottom: "1px solid rgba(255,255,255,0.06)",
            fontSize: 12,
            fontWeight: 600,
            color: "#636366",
            textTransform: "uppercase",
            letterSpacing: "0.05em",
            display: "flex",
            justifyContent: "space-between",
          }}
        >
          <span>Real-Time Activity Stream (Click row to inspect payload)</span>
          <span>{filteredEvents.length} events displayed</span>
        </div>

        <div style={{ overflowY: "auto", flex: 1 }}>
          {filteredEvents.length === 0 ? (
            <div
              style={{
                padding: "60px 24px",
                textAlign: "center",
                color: "#636366",
                fontSize: 14,
              }}
            >
              <div style={{ fontSize: 36, marginBottom: 12 }}>📡</div>
              <div style={{ color: "#e5e5ea", fontWeight: 500 }}>Live Radar Ready</div>
              <div style={{ fontSize: 12, marginTop: 6, color: "#636366" }}>
                Queries executed by TITAN or Playground appear here automatically across all serverless instances.
              </div>
            </div>
          ) : (
            filteredEvents.map((ev) => {
              const isOk = ev.success !== false;
              const pIcon = providerIcon[(ev.provider || "").toLowerCase()] || "◈";
              const mColor = modeColor[(ev.mode || "").toLowerCase()] || "#98989e";
              const isExpanded = expandedEventId === ev.id;

              return (
                <div
                  key={ev.id}
                  onClick={() => setExpandedEventId(isExpanded ? null : ev.id)}
                  style={{
                    padding: "12px 16px",
                    borderBottom: "1px solid rgba(255,255,255,0.05)",
                    background: !isOk ? "rgba(255,69,58,0.06)" : "transparent",
                    cursor: "pointer",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "12px",
                      flexWrap: "wrap",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
                      <span
                        style={{
                          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                          fontSize: 11,
                          color: "#8e8e93",
                        }}
                      >
                        {formatTime(ev.timestamp)}
                      </span>

                      <span
                        style={{
                          width: 8,
                          height: 8,
                          borderRadius: "50%",
                          background: isOk ? "#30d158" : "#ff453a",
                          display: "inline-block",
                        }}
                      />

                      {ev.mode && (
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            textTransform: "uppercase",
                            padding: "2px 8px",
                            borderRadius: "6px",
                            background: `${mColor}22`,
                            color: mColor,
                            border: `1px solid ${mColor}44`,
                          }}
                        >
                          {ev.mode}
                        </span>
                      )}

                      {ev.provider && (
                        <span
                          style={{
                            fontSize: 13,
                            fontWeight: 600,
                            color: "#f5f5f7",
                          }}
                        >
                          {pIcon} {ev.provider}{" "}
                          {ev.model && (
                            <span style={{ color: "#8e8e93", fontWeight: 400, fontSize: 12 }}>
                              ({ev.model})
                            </span>
                          )}
                        </span>
                      )}

                      {ev.reg_key && (
                        <span
                          style={{
                            fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                            fontSize: 11,
                            padding: "2px 7px",
                            borderRadius: "5px",
                            background: "rgba(255,255,255,0.05)",
                            color: "#aeaeb2",
                          }}
                        >
                          Key: {ev.reg_key}
                        </span>
                      )}
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                      {ev.tokens && (
                        <span
                          style={{
                            fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                            fontSize: 11,
                            color: "#8e8e93",
                          }}
                        >
                          {ev.tokens.total.toLocaleString()} tok
                        </span>
                      )}

                      {typeof ev.latency_ms === "number" && (
                        <span
                          style={{
                            fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                            fontSize: 12,
                            fontWeight: 600,
                            color:
                              ev.latency_ms < 1200
                                ? "#30d158"
                                : ev.latency_ms < 3500
                                ? "#ff9f0a"
                                : "#ff453a",
                          }}
                        >
                          {ev.latency_ms}ms
                        </span>
                      )}
                    </div>
                  </div>

                  {(ev.error || ev.message) && (
                    <div
                      style={{
                        marginTop: 6,
                        fontSize: 12,
                        color: isOk ? "#98989e" : "#ff6961",
                      }}
                    >
                      {ev.error || ev.message}
                    </div>
                  )}

                  {isExpanded && (ev.promptPreview || ev.responsePreview) && (
                    <div
                      style={{
                        marginTop: 10,
                        padding: "10px 12px",
                        borderRadius: "10px",
                        background: "rgba(255,255,255,0.04)",
                        border: "1px solid rgba(255,255,255,0.08)",
                        fontSize: 11,
                        fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                        color: "#d1d1d6",
                        display: "grid",
                        gap: "8px",
                      }}
                    >
                      {ev.promptPreview && (
                        <div>
                          <div style={{ color: "#8e8e93", marginBottom: 2 }}>PROMPT PREVIEW:</div>
                          <div style={{ whiteSpace: "pre-wrap" }}>{ev.promptPreview}</div>
                        </div>
                      )}
                      {ev.responsePreview && (
                        <div>
                          <div style={{ color: "#30d158", marginBottom: 2 }}>RESPONSE PREVIEW:</div>
                          <div style={{ whiteSpace: "pre-wrap" }}>{ev.responsePreview}</div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
