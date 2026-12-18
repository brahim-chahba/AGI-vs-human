import { describe, expect, it } from "vitest";
import { describeGrid } from "../../components/Grid";

describe("texte alternatif des grilles", () => {
  it("décrit la taille et les couleurs sans reposer sur la couleur seule", () => {
    const t = describeGrid([[0, 1], [2, 0]]);
    expect(t).toMatch(/2.?×.?2/);
    expect(t.toLowerCase()).toMatch(/bleu/);
    expect(t.toLowerCase()).toMatch(/orange/);
  });
});
