import assert from "node:assert/strict";
import test from "node:test";
import { easeProgress, interpolateNumber, interpolateVector } from "./animation.js";

test("linear animation interpolates scalars and vectors", () => {
  assert.equal(interpolateNumber(2, 6, easeProgress(0.25, "linear")), 3);
  assert.deepEqual(
    interpolateVector([0, 2, 4], [4, 6, 8], easeProgress(0.5, "linear")),
    [2, 4, 6],
  );
});

test("all easing curves are deterministic and reach their endpoints", () => {
  for (const easing of ["linear", "ease-in", "ease-out", "ease-in-out"] as const) {
    assert.equal(easeProgress(0, easing), 0);
    assert.equal(easeProgress(1, easing), 1);
  }
  assert.equal(easeProgress(0.5, "linear"), 0.5);
  assert.equal(easeProgress(0.5, "ease-in"), 0.25);
  assert.equal(easeProgress(0.5, "ease-out"), 0.75);
  assert.equal(easeProgress(0.5, "ease-in-out"), 0.5);
  assert.equal(easeProgress(0.25, "ease-in"), 0.0625);
  assert.equal(easeProgress(0.25, "ease-out"), 0.4375);
});

test("progress is clamped to the same absolute-time endpoint", () => {
  assert.equal(easeProgress(-2, "linear"), 0);
  assert.equal(easeProgress(3, "linear"), 1);
  assert.equal(interpolateNumber(5, 9, easeProgress(3, "linear")), 9);
});
