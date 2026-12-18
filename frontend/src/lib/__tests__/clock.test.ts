import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { addSample, clockOffset, resetClockQuality, seedFromView, serverNow } from "../clock";

describe("horloge serveur", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(1_000_000 * 1000)); resetClockQuality(); });
  afterEach(() => vi.useRealTimers());

  it("estime le décalage à partir d'un échange aller-retour (NTP)", () => {
    // Local clock 1 000 000 s; the server is 3 s ahead; 200 ms round trip, reply stamped at mid-flight.
    addSample(1_000_000, 1_000_000.2, 1_000_003.1);
    expect(clockOffset()).toBeCloseTo(3.0, 6);
    expect(serverNow()).toBeCloseTo(1_000_003, 3);
  });

  it("garde l'échantillon de plus faible latence", () => {
    addSample(1_000_000, 1_000_000.1, 1_000_003.05); // rtt 0.1 → offset 3.0
    addSample(1_000_000, 1_000_000.9, 1_000_010); // rtt 0.9: rejected (much worse)
    expect(clockOffset()).toBeCloseTo(3.0, 6);
  });

  it("ignore les échantillons aberrants", () => {
    addSample(1_000_000, 1_000_000.1, 1_000_003.05);
    addSample(1_000_001, 1_000_000, 0); // negative rtt
    addSample(1_000_000, 1_000_010, 0); // > 5 s
    expect(clockOffset()).toBeCloseTo(3.0, 6);
  });

  it("la vue initiale ne sert que tant qu'aucun échantillon n'existe", () => {
    seedFromView(1_000_050);
    expect(clockOffset()).toBeCloseTo(50, 6);
    addSample(1_000_000, 1_000_000.1, 1_000_003.05);
    seedFromView(1_000_999);
    expect(clockOffset()).toBeCloseTo(3.0, 6);
  });
});
