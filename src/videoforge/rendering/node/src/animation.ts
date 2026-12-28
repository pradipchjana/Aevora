import type { Easing, Vector3 } from "./contracts.js";

export function easeProgress(progress: number, mode: Easing): number {
  const value = Math.max(0, Math.min(1, progress));
  switch (mode) {
    case "ease-in":
      return value * value;
    case "ease-out":
      return 1 - (1 - value) ** 2;
    case "ease-in-out":
      return value < 0.5 ? 2 * value * value : 1 - ((-2 * value + 2) ** 2) / 2;
    default:
      return value;
  }
}

export function interpolateNumber(from: number, to: number, progress: number): number {
  return from + (to - from) * progress;
}

export function interpolateVector(
  from: Vector3,
  to: Vector3,
  progress: number,
): Vector3 {
  return [
    interpolateNumber(from[0], to[0], progress),
    interpolateNumber(from[1], to[1], progress),
    interpolateNumber(from[2], to[2], progress),
  ];
}
