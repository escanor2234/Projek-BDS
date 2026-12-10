export const HA_PERCENTILES = ["p50_ms", "p95_ms", "p99_ms"];

function median(values) {
  const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!sorted.length) return null;
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function tally(values, passed) {
  const measured = values.filter((value) => value != null && value !== "" && value !== "NOT_TESTED");
  return measured.length ? { passed: measured.filter(passed).length, total: measured.length } : null;
}

export function summarizeHA(visibleRows, scenarioRows) {
  const groups = new Map();
  for (const row of visibleRows) {
    const key = row.downtime_s ?? row.scale ?? "legacy";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups].sort(([a], [b]) => typeof a === "number" && typeof b === "number" ? a - b : 0)
    .map(([key, rows]) => {
      const readRows = rows.filter((r) => r.phase !== "recovery_write");
      const counted = readRows.filter((r) => Number.isFinite(r.n) && Number.isFinite(r.success));
      const attempts = counted.reduce((sum, row) => sum + row.n, 0);
      const successes = counted.reduce((sum, row) => sum + row.success, 0);
      const runIds = new Set(rows.map((r) => r.run_id).filter(Boolean));
      // PostgreSQL writes are recorded separately on RW, including when RO is selected.
      const related = scenarioRows.filter((r) => (r.downtime_s ?? r.scale ?? "legacy") === key && runIds.has(r.run_id));
      const during = related.filter((r) => r.phase === "during");
      return {
        label: typeof key === "number" ? (key === 0 ? "Tanpa downtime" : `${key} dtk`) : key === "legacy" ? "Historis" : key,
        runs: rows.length,
        ...Object.fromEntries(HA_PERCENTILES.map((metric) => [metric, median(readRows.map((r) => r[metric]))])),
        attempts,
        successes,
        successPct: attempts ? successes / attempts * 100 : null,
        firstWrite: tally(during.map((r) => r.first_write_status), (status) => status === "SUCCESS"),
        firstWriteS: median(during.map((r) => r.first_write_s)),
        verified: tally(related.filter((r) => r.phase === "recovery" || r.phase === "recovery_write").map((r) => (
          r.verified_replicas ?? (r.verified_primary == null || r.verified_replica == null
            ? null : r.verified_primary && r.verified_replica)
        )), Boolean),
      };
    });
}
