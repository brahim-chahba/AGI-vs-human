export type Grid = number[][];
export type GameState =
  | "LOBBY" | "QUESTION_INTRO" | "QUESTION_OPEN" | "QUESTION_CLOSED"
  | "RESULTS" | "LEADERBOARD" | "PODIUM" | "ENDED";

export interface Example { input: Grid; output: Grid; skill?: string; new?: boolean }
export interface Option { letter: string; kind: "grid" | "insufficient_information"; grid: Grid | null; label?: string }

export interface PublicQuestion {
  key: string; index: number; total: number;
  roundId: string; phaseId: string; roundLabel: string; phaseLabel: string;
  instruction: string; windowS: number; confidence: boolean; scored: boolean;
  countdownUntil: number | null; openedAt: number | null; deadline: number | null; closedAt: number | null;
  shortened: boolean;
  examples?: Example[]; test?: Grid; options?: Option[];
}

export interface AiRoster { system: string; label: string; skipped: boolean; sourceLabel: string }

export interface TraceEntry {
  tMs: number; kind?: string; status?: string; latencyMs?: number | null;
  program?: unknown; skill?: string | null; allMatch?: boolean; compatible?: number; checked?: number;
  appliedToTest?: boolean; error?: string | null;
}

export interface AiResult {
  system: string; label: string; status: string; choice: string | null; correct: boolean | null;
  elapsedMs: number | null; late: boolean; confidence: number | null; modelCalls: number; toolCalls: number;
  source: string; sourceLabel: string; model: string | null; recordedAt: string | null; error: string | null;
  trace: TraceEntry[] | null;
}

export interface StageResult {
  key: string; phaseLabel: string; correct: string | null; scored: boolean; skipped: boolean; shortened: boolean;
  options: Option[]; examples: Example[]; test: Grid; counts: Record<string, number>;
  responses: number; eligible: number; classAnswer: string | null; medianTimeMs: number | null;
  insufficient: number; meanConfidence: number | null; ais: AiResult[];
  rule?: string; steps?: { label: string; grid: Grid }[]; roundLabel?: string; discussion?: string;
}

export interface Results extends StageResult {
  stages?: StageResult[];
  revision?: {
    cohort: number; initialResponses: number; revisionResponses: number; paired: number; changed: number;
    initialInsufficient: number; targetBefore: number; targetAfter: number; dropouts: number;
  };
}

export interface BoardRow {
  id: string; name: string; kind: "human" | "ai"; system: string | null; score: number; correct: number;
  rank: number; prevRank: number | null; gained: number;
}
export interface BoardSummary {
  humans: number; bestHuman: { name: string; score: number; rank: number } | null; classAverage: number | null;
  ais: { system: string; label: string; score: number; rank: number }[]; questionsScored: string[]; aiSource: string;
}

export interface ScreenView {
  role: "screen" | "host"; code: string; state: GameState; revision: number; serverTime: number;
  packTitle: string; aiMode: string; aiModeLabel: string; joinUrl: string;
  players: { count: number; names: string[] };
  ais: AiRoster[];
  clock: { startedAt: number | null; durationS: number };
  question: PublicQuestion | null;
  results?: Results;
  leaderboard?: { rows: BoardRow[]; summary: BoardSummary };
  podium?: { step: number };
  discussion?: string;
}

export interface HostExtras {
  next: string | null; cue: string; canLock: boolean; canSkip: boolean; skippedSystems: string[];
  aiJobs: { system: string; status: string }[];
  players: { id: string; name: string; pseudonym: string; active: boolean }[];
  budget: { max_requests: number | null; requests_used: number; max_cost: number | null; cost_used: number | null } | null;
}
export interface HostView extends ScreenView { role: "host"; gameUuid: string; host: HostExtras }

export interface Receipt { receiptId: string; questionKey: string; choice: string; confidence: number | null; receivedAt: number; requestId: string }

export interface PlayerView {
  role: "player"; code: string; state: GameState; revision: number; serverTime: number;
  me: { id: string; name: string; active: boolean };
  question: PublicQuestion | null; aiModeLabel: string;
  eligible?: boolean; myAnswer?: Receipt;
  myResult?: { correct: boolean | null; points: number; scored: boolean };
  roundSummary?: boolean | null;
  standing?: { rank: number; score: number; of: number; gained?: number };
}

export type AnyView = ScreenView | HostView | PlayerView;
