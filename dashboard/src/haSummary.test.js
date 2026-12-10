import assert from "node:assert/strict";
import { test } from "node:test";
import { summarizeHA } from "./haSummary.js";

test("summarizes selected reads and links write results by run and downtime", () => {
  const first = { run_id: "a", downtime_s: 10, phase: "during", n: 10, success: 9, p95_ms: 20 };
  const second = { ...first, run_id: "b", n: 100, success: 100, p95_ms: 40 };
  const later = { ...first, downtime_s: 30, success: 0, p95_ms: null };
  const [summary, noSuccessfulRead] = summarizeHA([later, first, second], [
    first, second, later,
    { ...first, first_write_status: "FAILED_AS_EXPECTED" },
    { ...second, first_write_status: "SUCCESS", first_write_s: 0.1 },
    { ...first, phase: "recovery_write", verified_primary: true, verified_replica: true },
    { ...second, phase: "recovery", verified_replicas: false },
    { ...first, run_id: "unselected", first_write_status: "SUCCESS" },
  ]);

  assert.equal(summary.label, "10 dtk");
  assert.equal(summary.p95_ms, 30);
  assert.equal(summary.p99_ms, null);
  assert.equal(summary.successPct, 109 / 110 * 100);
  assert.deepEqual(summary.firstWrite, { passed: 1, total: 2 });
  assert.equal(summary.firstWriteS, 0.1);
  assert.deepEqual(summary.verified, { passed: 1, total: 2 });
  assert.equal(noSuccessfulRead.successPct, 0);
  assert.equal(noSuccessfulRead.p95_ms, null);
  assert.equal(noSuccessfulRead.firstWrite, null);
});

test("does not count recovery writes as read attempts", () => {
  const row = { downtime_s: 10, phase: "recovery_write", n: 1, success: 1, p95_ms: 14 };
  const [summary] = summarizeHA([row], [row]);
  assert.equal(summary.successPct, null);
  assert.equal(summary.p95_ms, null);
});
