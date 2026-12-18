// Answer marks: shape + colour + letter, so options are distinguishable without colour.
export const MARKS: Record<string, { shape: string; color: string; name: string }> = {
  A: { shape: "▲", color: "var(--color-oa)", name: "triangle" },
  B: { shape: "◆", color: "var(--color-ob)", name: "losange" },
  C: { shape: "●", color: "var(--color-oc)", name: "rond" },
  D: { shape: "■", color: "var(--color-od)", name: "carré" },
};

export function Mark({ letter, className = "" }: { letter: string; className?: string }) {
  const m = MARKS[letter] ?? MARKS.A;
  return (
    <span className={`inline-flex items-center justify-center rounded-md font-display font-black text-white ${className}`} style={{ background: m.color }} aria-label={`Option ${letter} (${m.name})`}>
      <span aria-hidden className="leading-none">{m.shape}</span>
    </span>
  );
}
