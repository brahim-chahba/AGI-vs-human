import type { Grid as G } from "../lib/types";

const NAMES = ["vide", "bleu", "orange", "vert", "violet"];
const FILL = ["var(--color-c0)", "var(--color-c1)", "var(--color-c2)", "var(--color-c3)", "var(--color-c4)"];

export function describeGrid(g: G): string {
  const counts = [0, 0, 0, 0, 0];
  g.forEach((r) => r.forEach((v) => counts[v]++));
  const parts = counts.slice(1).map((n, i) => (n ? `${n} ${NAMES[i + 1]}` : "")).filter(Boolean);
  return `Grille ${g.length}×${g[0]?.length ?? 0}${parts.length ? " : " + parts.join(", ") : " vide"}`;
}

/**
 * Square-cell grid sized by its container width. Colours are doubled by digits (1–4) when cells are
 * large enough, so the task never relies on colour alone.
 */
export function Grid({ grid, size, digits = "auto", highlight, className = "", label, mismatches }: {
  grid: G; size: number | string; digits?: "auto" | "on" | "off"; highlight?: "ok" | "bad" | "new" | null; className?: string; label?: string;
  /** Cells to mark as wrong ("r,c"), drawn with an outline and a cross, not by colour alone. */
  mismatches?: Set<string>;
}) {
  const rows = grid.length;
  const cols = grid[0]?.length ?? 0;
  const px = typeof size === "number" ? size : undefined;
  const showDigits = digits === "on" || (digits === "auto" && px !== undefined && px / Math.max(rows, cols) >= 22);
  const ring = highlight === "ok" ? "ring-4 ring-ok" : highlight === "bad" ? "ring-4 ring-bad" : highlight === "new" ? "ring-4 ring-signal" : "";
  return (
    <div
      role="img"
      aria-label={label ?? describeGrid(grid)}
      className={`grid shrink-0 gap-[2px] rounded-[6px] bg-line p-[2px] ${ring} ${className}`}
      style={{ width: size, aspectRatio: `${cols} / ${rows}`, gridTemplateColumns: `repeat(${cols}, 1fr)`, containerType: "inline-size" }}
    >
      {grid.flatMap((row, r) =>
        row.map((v, c) => (
          <div
            key={`${r}-${c}`}
            className={`relative flex items-center justify-center rounded-[2px] font-mono font-medium leading-none text-white/80 ${mismatches?.has(`${r},${c}`) ? "outline outline-2 -outline-offset-2 outline-bad" : ""}`}
            style={{ background: FILL[v] ?? "#f0f", fontSize: `calc(100cqw / ${cols} * 0.42)` }}
          >
            {mismatches?.has(`${r},${c}`) ? <span className="text-bad">×</span> : showDigits && v ? v : null}
          </div>
        )),
      )}
    </div>
  );
}

export function Legend({ className = "" }: { className?: string }) {
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-ink-2 ${className}`} aria-label="Légende des couleurs">
      {[1, 2, 3, 4].map((v) => (
        <span key={v} className="inline-flex items-center gap-1.5">
          <span className="inline-flex h-[1.1em] w-[1.1em] items-center justify-center rounded-[3px] font-mono text-[0.75em] text-white/85" style={{ background: FILL[v] }}>{v}</span>
          {NAMES[v]}
        </span>
      ))}
    </div>
  );
}
