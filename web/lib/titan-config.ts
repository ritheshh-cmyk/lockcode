/**
 * TITAN remote configuration.
 *
 * Central place for everything the desktop client used to hardcode. Values are
 * served from /api/bridge/config so prompt and noise-list changes ship without
 * rebuilding the Cython executable.
 *
 * Resolution order: Supabase `admin_config` row -> bundled defaults.
 */

import { supabaseAdmin } from "@/lib/supabase";

export type TitanConfig = {
  version: number;
  updatedAt: string;
  /** Exact, case-insensitive lines to drop from captured text. */
  noiseExact: string[];
  /** Case-insensitive line prefixes to drop. */
  noisePrefixes: string[];
  /** Regex source strings; the client compiles them defensively. */
  noisePatterns: string[];
  /** Regex sources removed from *within* a line; OCR often merges chrome. */
  noiseSubstrings: string[];
  /** Markers that start the question block in a captured page. */
  sectionStartMarkers: string[];
  /** Markers that end the question block. */
  sectionEndMarkers: string[];
  capture: {
    /** Width used for protected captures. */
    maxWidth: number;
    /** First retry width for MCQ OCR when options are missing. */
    mcqRetryWidth: number;
    /** 0 = native window size, used as the final OCR attempt. */
    fullWidth: number;
  };
  limits: {
    /** Maximum characters forwarded to the model. */
    maxPromptChars: number;
    /** Minimum answer options required before accepting MCQ text. */
    minAnswerOptions: number;
  };
};

export const TITAN_CONFIG_VERSION = 1;

/** Portal chrome that varies in OCR spacing, so exact matching alone misses it. */
const NOISE_PATTERNS = [
  // Require the explicit "No"/"Number"/colon form so a real header such as
  // "Question 7" is never stripped as portal chrome.
  "^q(?:uestion|auestion)?\\s*(?:no\\.?|number)\\s*[:\\-.]?\\s*\\d*$",
  "^q(?:uestion|auestion)\\s*[:\\-]\\s*\\d*$",
  "^(?:time\\s*left|timeleft)\\s*[:\\-]?\\s*[\\d:.\\s]+$",
  "^total\\s+\\w*\\s*(?:questions?|auestions?)?\\s*\\d*$",
  "^max\\s*attemp\\w*\\s*[:\\-]?\\s*\\d*$",
  "^section\\s+[a-z][a-z\\s&/]{0,40}$",
  "^(?:question|auestion)\\s+(?:palette|paper)\\b.*$",
  "^(?:not\\s+)?(?:answered|visited)\\s*[:\\-]?\\s*\\d*$",
  "^(?:mark\\s+(?:for|tor)\\s+review(?:\\s*&\\s*next)?|clear\\s+response|save\\s*&\\s*next)$",
  "^instructions?\\b.*$",
  "^directions?\\s+(?:for|to)\\s+the\\s+question\\b.*$",
  "^(?:hit\\s*bullseye|whitbullseye)\\b.*$",
  "^report\\s+(?:an?\\s+)?(?:issue|problem|error|question)\\b.*$",
  "^(?:candidate|student)\\s+(?:name|id)\\s*[:\\-].*$",
  "^(?:roll|reg(?:istration)?)\\s*(?:no|number)\\.?\\s*[:\\-].*$",
  "^(?:test|assessment)\\s+id\\s*[:\\-].*$",
];

const NOISE_EXACT = [
  "save & next",
  "save and next",
  "save",
  "mark for review",
  "mark for review & next",
  "mark for review and next",
  "unmark",
  "clear response",
  "clear selection",
  "clear answer",
  "reset",
  "previous",
  "previous question",
  "prev",
  "next",
  "next question",
  "submit",
  "submit test",
  "submit exam",
  "submit assessment",
  "end test",
  "finish",
  "finish test",
  "instructions",
  "view instructions",
  "read instructions",
  "question palette",
  "question paper",
  "legend",
  "answered",
  "not answered",
  "unanswered",
  "not visited",
  "marked for review",
  "answered & marked for review",
  "answered and marked for review",
  "rough sheet",
  "scratchpad",
  "calculator",
  "fullscreen",
  "exit fullscreen",
  "report issue",
  "report a problem",
  "report question",
  "report an issue",
  "help",
  "support",
  "chat with support",
  "logout",
  "log out",
  "sign out",
  "skip to main content",
  "skip to content",
  "back",
  "forward",
  "reload",
  "refresh",
  "new tab",
  "bookmarks",
  "extensions",
  "downloads",
  "history",
  "settings",
  "zoom in",
  "zoom out",
  "reset zoom",
  "proctoring active",
  "webcam",
  "microphone",
  "screen sharing",
  "stop sharing",
  "hide",
  "expand",
  "collapse",
  "menu",
  "profile",
  "notifications",
  "search",
  "time remaining",
  "time left",
  "remaining time",
  "timer",
  "hitbullseye",
  "hit bullseye",
  "whitbullseye",
  "question no",
  "question no:",
  "question number",
  "timeleft",
  "total io",
  "max attemp",
  "max attempt",
  "auestion palette",
  "auestion paper",
  "mark tor review",
];

const NOISE_PREFIXES = [
  "powered by ",
  "copyright ",
  "©",
  "all rights reserved",
  "terms of service",
  "terms & conditions",
  "privacy policy",
  "candidate name:",
  "candidate id:",
  "roll no:",
  "roll number:",
  "test id:",
  "assessment id:",
  "logged in as",
  "session id:",
  "time remaining:",
  "time left:",
  "remaining time:",
  "answered:",
  "not answered:",
  "not visited:",
  "marked for review:",
  "total questions:",
  "attempted:",
  "clicking the 'submit'",
  "clicking the submit",
];

/**
 * Chrome that OCR often merges onto a single line with the question, so it
 * must be removed from *within* a line rather than by whole-line matching.
 * Patterns tolerate common OCR garbling ("auestjon", "Vtsited", "attemp_").
 */
const NOISE_SUBSTRINGS = [
  "mark\\s+(?:for|tor)\\s+review(?:\\s*&\\s*next)?",
  "total\\s+\\w*\\s*(?:questions?|auestions?|auestjons?|auestion)?\\s*[:\\-]?\\s*\\d*",
  "(?:q|au)uest(?:ion|jon)\\s+(?:palette|paper)\\s*[:\\-]?\\s*\\d*",
  "max\\s*attemp\\w*\\s*[:\\-]?\\s*\\d*",
  "instructions?",
  "not\\s+answered(?:\\s+for)?(?:\\s+not\\s+v(?:isited|tsited))?",
  "clear\\s+response",
  "save\\s*&\\s*next",
  "(?:hit\\s*bullseye|whitbullseye)",
  "report\\s+(?:an?\\s+)?(?:issue|problem|error|question)",
  "question\\s+palette",
  "question\\s+paper",
  "time\\s*left\\s*[:\\-]?\\s*[\\d:.\\s]+",
  "timeleft\\s*[:\\-]?\\s*[\\d:.\\s]+",
  "q(?:uestion|auestion)?\\s*no\\.?\\s*[:\\-]?\\s*\\d+",
  "^[\\s:;,.|\\-]+$",
];

const SECTION_START_MARKERS = [
  "select the correct answer",
  "choose the correct option",
  "choose the correct answer",
  "select one",
  "select the right answer",
  "question no",
  "question :",
];

const SECTION_END_MARKERS = [
  "confirmation",
  "next question",
  "previous question",
  "time remaining",
  "save & next",
  "mark for review",
];

export const DEFAULT_TITAN_CONFIG: TitanConfig = {
  version: TITAN_CONFIG_VERSION,
  updatedAt: "builtin",
  noiseExact: NOISE_EXACT,
  noisePrefixes: NOISE_PREFIXES,
  noisePatterns: NOISE_PATTERNS,
  noiseSubstrings: NOISE_SUBSTRINGS,
  sectionStartMarkers: SECTION_START_MARKERS,
  sectionEndMarkers: SECTION_END_MARKERS,
  capture: { maxWidth: 1600, mcqRetryWidth: 0, fullWidth: 0 },
  limits: { maxPromptChars: 35000, minAnswerOptions: 2 },
};

const CACHE_TTL_MS = 60_000;
let cached: TitanConfig | null = null;
let lastFetch = 0;

function parseConfigValue(raw: unknown): Partial<TitanConfig> | null {
  if (!raw) return null;
  try {
    const parsed = typeof raw === "string" ? JSON.parse(raw) : raw;
    return parsed && typeof parsed === "object" ? (parsed as Partial<TitanConfig>) : null;
  } catch {
    return null;
  }
}

function mergeConfig(base: TitanConfig, override: Partial<TitanConfig>): TitanConfig {
  const asStrings = (value: unknown, fallback: string[]): string[] => {
    if (!Array.isArray(value)) return fallback;
    const cleaned = value.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
    return cleaned.length ? cleaned : fallback;
  };
  const number = (value: unknown, fallback: number): number =>
    typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : fallback;

  return {
    version: number(override.version, base.version),
    updatedAt: new Date().toISOString(),
    noiseExact: asStrings(override.noiseExact, base.noiseExact),
    noisePrefixes: asStrings(override.noisePrefixes, base.noisePrefixes),
    noisePatterns: asStrings(override.noisePatterns, base.noisePatterns),
    noiseSubstrings: asStrings(override.noiseSubstrings, base.noiseSubstrings),
    sectionStartMarkers: asStrings(override.sectionStartMarkers, base.sectionStartMarkers),
    sectionEndMarkers: asStrings(override.sectionEndMarkers, base.sectionEndMarkers),
    capture: {
      maxWidth: number(override.capture?.maxWidth, base.capture.maxWidth),
      mcqRetryWidth: number(override.capture?.mcqRetryWidth, base.capture.mcqRetryWidth),
      fullWidth: number(override.capture?.fullWidth, base.capture.fullWidth),
    },
    limits: {
      maxPromptChars: number(override.limits?.maxPromptChars, base.limits.maxPromptChars),
      minAnswerOptions: number(override.limits?.minAnswerOptions, base.limits.minAnswerOptions),
    },
  };
}

/** Return the effective config, preferring the Supabase override row. */
export async function getTitanConfig(): Promise<TitanConfig> {
  const now = Date.now();
  if (cached && now - lastFetch < CACHE_TTL_MS) return cached;

  try {
    const { data, error } = await supabaseAdmin
      .from("admin_config")
      .select("key, value")
      .eq("key", "titan_client_config")
      .maybeSingle();

    if (!error && data?.value) {
      const override = parseConfigValue(data.value);
      if (override) {
        cached = mergeConfig(DEFAULT_TITAN_CONFIG, override);
        lastFetch = now;
        return cached;
      }
    }
  } catch {
    /* fall through to bundled defaults */
  }

  cached = { ...DEFAULT_TITAN_CONFIG, updatedAt: new Date().toISOString() };
  lastFetch = now;
  return cached;
}