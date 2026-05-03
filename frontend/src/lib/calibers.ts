// Caliber (stack-attach diameter) helpers — mirrors backend/app/physics/calibers.py
// so the TankEditor can filter tanks by caliber without an extra API roundtrip.

const PROFILE_DIAMETER_M: Record<string, number> = {
  size0: 0.625,
  size1: 1.25,
  size1p5: 1.875,
  size2: 2.5,
  size3: 3.75,
  size4: 5.0,
  // Spaceplane equivalents — same diameter mapping for height/aspect purposes
  // even though they don't stack-mix with rocketry.
  mk1: 1.25,
  mk2: 2.5,
  mk3: 3.75,
};

/** Largest known stack diameter (m) among the given bulkhead profiles, or 0. */
export function diameterForPart(profiles: string[]): number {
  let max = 0;
  for (const p of profiles) {
    const d = PROFILE_DIAMETER_M[p];
    if (d != null && d > max) max = d;
  }
  return max;
}

/** True if the part has any stack-attach profile matching the given caliber. */
export function partMatchesCaliber(profiles: string[], caliberM: number, tolM = 0.01): boolean {
  for (const p of profiles) {
    const d = PROFILE_DIAMETER_M[p];
    if (d != null && Math.abs(d - caliberM) < tolM) return true;
  }
  return false;
}
