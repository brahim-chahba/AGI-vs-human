import { useEffect, useState } from "react";

export function useViewport() {
  const [vp, setVp] = useState({ w: window.innerWidth, h: window.innerHeight });
  useEffect(() => {
    const on = () => setVp({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return vp;
}

/** Pixel size for a grid so that `count` of them fit across `share` of the width and `hShare` of the height. */
export function fit(vp: { w: number; h: number }, wShare: number, count: number, hShare: number, max = 9999): number {
  return Math.floor(Math.min((vp.w * wShare) / count, vp.h * hShare, max));
}
