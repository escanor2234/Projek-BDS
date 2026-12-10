import { useEffect, useMemo, useState } from "react";
import {
  BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, Legend, ResponsiveContainer
} from "recharts";
import {
  Activity, ArrowRight, BarChart3, CheckCircle2, Database,
  HardDrive, Home, Leaf, Search, Server, Zap
} from "lucide-react";
import { HA_PERCENTILES, summarizeHA } from "./haSummary.js";

const DB_COLORS = {
  PostgreSQL: "#256D5B",
  MongoDB: "#689938",
  ClickHouse: "#D98A2B",
};

function pivotByScale(rows, metricKey) {
  const scales = ["300K", "600K", "900K"];
  return scales.map((sc) => {
    const out = { scale: sc };
    rows.filter((r) => r.scale === sc).forEach((r) => {
      out[r.database] = r[metricKey];
    });
    return out;
  });
}

const HA_LABELS = {
  primary_down: "Primary mati", replica_down: "Replika mati", secondary_down: "Secondary mati",
  node1_down: "Node 1 mati", node2_down: "Node 2 mati", baseline: "Sebelum downtime",
  during: "Saat node mati", recovery: "Setelah node kembali", recovery_write: "Uji tulis setelah pulih",
};
const HA_COLORS = ["#6f9354", "#256d5b", "#b9771c"];
const haNumber = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 3 });

function HAResults({ rows }) {
  const [filters, setFilters] = useState({});
  const values = (source, key) => [...new Set(source.map((r) => r[key]).filter(Boolean))];
  const choose = (key, options, fallback) => [filters[key], fallback, options[0]].find((v) => options.includes(v));
  const databases = values(rows, "database");
  const database = choose("database", databases);
  const dbRows = rows.filter((r) => r.database === database);
  const scenarios = values(dbRows, "scenario");
  const scenario = choose("scenario", scenarios, "primary_down");
  const scenarioRows = dbRows.filter((r) => r.scenario === scenario);
  const phases = values(scenarioRows, "phase");
  const phase = choose("phase", phases, "during");
  const phaseRows = scenarioRows.filter((r) => r.phase === phase);
  const paths = values(phaseRows, "path");
  const path = choose("path", paths, "HAProxy RO");
  const visibleRows = phaseRows.filter((r) => r.path === path);
  const summary = summarizeHA(visibleRows, scenarioRows);
  const filter = (key, label, value, options) => options.length > 0 && (
    <label>
      <span>{label}</span>
      <select className="select" value={value} onChange={(e) => setFilters({
        ...filters,
        ...(key === "database" ? { scenario: undefined, path: undefined } : {}),
        ...(key === "scenario" ? { path: undefined } : {}),
        [key]: e.target.value,
      })}>
        {options.map((option) => <option key={option} value={option}>{HA_LABELS[option] ?? option}</option>)}
      </select>
    </label>
  );
  const show = (value, unit = "") => value == null || value === "" ? "-" : `${value}${unit}`;
  const verified = (value) => value == null ? "-" : value ? "Yes" : "No";
  const ratio = (value) => value ? `${value.passed}/${value.total}` : "Tidak tersedia";

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <div className="panel-title-wrap">
            <span className="code-pill">E8</span>
            <h3 className="panel-title" id="ha-results-title">High Availability &amp; Failover</h3>
          </div>
          <p className="panel-sub">Bandingkan hasil antar durasi downtime. Pilih database, skenario, dan fase untuk melihat ringkasannya.</p>
        </div>
      </div>
      {rows.length ? (
        <>
          <div className="filters ha-filters">
            {filter("database", "Database", database, databases)}
            {filter("scenario", "Skenario", scenario, scenarios)}
            {filter("phase", "Fase", phase, phases)}
            {filter("path", "Jalur HAProxy", path, paths)}
          </div>
          {visibleRows.length ? (
            <>
              <div className="grid-2 ha-charts">
                <section className="ha-card">
                  <h4>Latensi baca (ms)</h4>
                  <p className="panel-sub">Median P50, P95, dan P99 antar ulangan. Hanya baca yang berhasil.</p>
                  {summary.some((r) => HA_PERCENTILES.some((metric) => r[metric] != null)) ? (
                    <ResponsiveContainer width="100%" height={235}>
                      <BarChart data={summary}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="label" />
                        <YAxis width={44} />
                        <Tooltip formatter={(v) => `${haNumber.format(v)} ms`} labelFormatter={(label, items) => (
                          `${label} (${items[0]?.payload.runs ?? 0} ulangan)`
                        )} />
                        <Legend />
                        {HA_PERCENTILES.map((metric, i) => (
                          <Bar key={metric} dataKey={metric} name={metric.split("_")[0].toUpperCase()} fill={HA_COLORS[i]} maxBarSize={32} radius={[4, 4, 0, 0]} />
                        ))}
                      </BarChart>
                    </ResponsiveContainer>
                  ) : <p className="ha-empty">Latensi baca tidak tersedia untuk pilihan ini.</p>}
                </section>
                <section className="ha-card">
                  <h4>Keberhasilan baca (%)</h4>
                  <p className="panel-sub">Total baca sukses dibagi total percobaan dari semua ulangan.</p>
                  {summary.some((r) => r.successPct != null) ? (
                    <>
                      <ResponsiveContainer width="100%" height={210}>
                        <BarChart data={summary}>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} />
                          <XAxis dataKey="label" />
                          <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} width={48} tickFormatter={(v) => `${v}%`} />
                          <Tooltip formatter={(v, _name, { payload }) => [
                            `${haNumber.format(v)}% (${haNumber.format(payload.successes)}/${haNumber.format(payload.attempts)})`, "Baca sukses",
                          ]} />
                          <Bar dataKey="successPct" name="Baca sukses" fill={HA_COLORS[1]} maxBarSize={44} radius={[4, 4, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                      <ul className="ha-read-rates" aria-label="Persentase baca sukses per durasi">
                        {summary.map((r) => <li key={r.label}>{r.label}: <strong>{r.successPct == null ? "-" : `${haNumber.format(r.successPct)}%`}</strong></li>)}
                      </ul>
                    </>
                  ) : <p className="ha-empty">Jumlah percobaan baca tidak tersedia untuk pilihan ini.</p>}
                </section>
              </div>
              {summary.some((r) => r.firstWrite || r.verified || r.firstWriteS != null) && (
                <section className="ha-write">
                  <h4>Tulis dan replikasi</h4>
                  <p className="panel-sub">Tulis saat node mati, verifikasi setelah node kembali.{database === "PostgreSQL + HAProxy" ? " Probe tulis memakai jalur HAProxy RW." : ""}</p>
                  <div className="ha-write-grid">
                    {summary.map((r) => (
                      <section className="ha-card" key={r.label}>
                        <h5>{r.label}</h5>
                        <dl>
                          <dt>Tulis pertama berhasil</dt><dd>{ratio(r.firstWrite)}</dd>
                          {r.firstWriteS != null && <><dt>Median waktu hingga tulis sukses</dt><dd>{haNumber.format(r.firstWriteS)} dtk</dd></>}
                          <dt>Replikasi terverifikasi</dt><dd>{ratio(r.verified)}</dd>
                        </dl>
                      </section>
                    ))}
                  </div>
                </section>
              )}
              <details className="ha-details">
                <summary>Lihat detail per ulangan ({visibleRows.length})</summary>
                <div className="ha-table" role="region" aria-labelledby="ha-results-title" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">Database / Run</th>
                    <th scope="col">Scenario / Phase</th>
                    <th scope="col">Path / Target</th>
                    <th scope="col">Availability</th>
                    <th scope="col">Read Latency</th>
                    <th scope="col">Recovery &amp; Writes</th>
                    <th scope="col">Verification</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((r, i) => (
                    <tr key={i}>
                      <td><strong>{show(r.database)}</strong><div>{show(r.run_id)}</div>{r.scale && <div>Scale: {r.scale}</div>}</td>
                      <td>
                        <strong>{show(r.scenario)}</strong>
                        <div>Phase: {show(r.phase)}</div>
                        <div>Downtime: {show(r.downtime_s, " s")}</div>
                      </td>
                      <td>{show(r.path ?? r.target)}</td>
                      <td>
                        <div>Attempts: {show(r.n)}</div>
                        <div>Successes: {show(r.success)}</div>
                        <div>Errors: {show(r.error)}</div>
                        <strong>Error rate: {show(r.error_rate_pct, "%")}</strong>
                      </td>
                      <td>{r.phase === "recovery_write" ? "-" : (
                        <>
                          {r.avg_ms != null && <div>Avg: {show(r.avg_ms, " ms")}</div>}
                          <div>P50: {show(r.p50_ms, " ms")}</div>
                          <div>P95: {show(r.p95_ms, " ms")}</div>
                          <div>P99: {show(r.p99_ms, " ms")}</div>
                        </>
                      )}</td>
                      <td>
                        {!r.phase && r.failover_time_s != null && <div>Failover: {show(r.failover_time_s, " s")}</div>}
                        <div>First successful read: {show(r.first_read_s, " s")}</div>
                        <div>First write status: {show(r.first_write_status)}</div>
                        <div>First successful write: {show(r.first_write_s, " s")}</div>
                        <div>Recovery write: {show(r.recovery_write_status)}</div>
                        {r.write_latency_ms != null && <div>Write probe latency: {show(r.write_latency_ms, " ms")}</div>}
                        {"stop_s" in r && <div>Stop: {show(r.stop_s, " s")}</div>}
                      </td>
                      <td>
                        {"verified_primary" in r ? (
                          <><div>Primary: {verified(r.verified_primary)}</div><div>Replica: {verified(r.verified_replica)}</div></>
                        ) : <div>Replicas: {verified(r.verified_replicas)}</div>}
                        {"verification_s" in r && <div>Time: {show(r.verification_s, " s")}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
                </div>
              </details>
            </>
          ) : <p className="panel-sub">No E8 results match these filters.</p>}
        </>
      ) : <p className="panel-sub">No E8 results available.</p>}
    </section>
  );
}

export default function App() {
  const [tab, setTab] = useState("home");
  const [heroScrolled, setHeroScrolled] = useState(false);
  const [focusMetric, setFocusMetric] = useState("e1");
  const [bench, setBench] = useState(null);
  const [health, setHealth] = useState(null);
  const [annual, setAnnual] = useState([]);
  const [taxonomy, setTaxonomy] = useState({ kingdoms: [], top_families: [] });
  const [provinces, setProvinces] = useState([]);
  const [featured, setFeatured] = useState([]);

  // Explorer state
  const [kingdom, setKingdom] = useState("ALL");
  const [year, setYear] = useState("");
  const [search, setSearch] = useState("");
  const [occList, setOccList] = useState([]);
  const [selectedOcc, setSelectedOcc] = useState(null);
  const [loadingOcc, setLoadingOcc] = useState(false);

  useEffect(() => {
    if (tab === "home") {
      document.documentElement.classList.add("snap-home");
    } else {
      document.documentElement.classList.remove("snap-home");
    }
    return () => document.documentElement.classList.remove("snap-home");
  }, [tab]);

  useEffect(() => {
    const onScroll = () => setHeroScrolled(window.scrollY > 36);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    fetch("/api/benchmarks/summary").then((r) => r.json()).then(setBench).catch(() => {});
    fetch("/health").then((r) => r.json()).then((d) => setHealth(d.services)).catch(() => {});
    fetch("/api/analytics/annual").then((r) => r.ok ? r.json() : []).then(setAnnual).catch(() => {});
    fetch("/api/analytics/taxonomy").then((r) => r.ok ? r.json() : { kingdoms: [], top_families: [] }).then(setTaxonomy).catch(() => {});
    fetch("/api/analytics/provinces").then((r) => r.ok ? r.json() : []).then(setProvinces).catch(() => {});
    fetch("/api/species/featured").then((r) => r.ok ? r.json() : []).then(setFeatured).catch(() => {});
  }, []);

  const loadOccurrences = async (overrideSearch) => {
    setLoadingOcc(true);
    try {
      const q = overrideSearch !== undefined ? overrideSearch : search;
      const params = new URLSearchParams({ limit: "16" });
      if (kingdom !== "ALL") params.set("kingdom", kingdom);
      if (year) params.set("year", year);
      if (q.trim()) params.set("search", q.trim());
      const res = await fetch(`/api/occurrences?${params.toString()}`);
      if (res.ok) setOccList(await res.json());
    } finally {
      setLoadingOcc(false);
    }
  };

  useEffect(() => {
    if (tab === "explorer" && occList.length === 0) {
      loadOccurrences();
    }
  }, [tab]);

  const handleHeroSearch = (e) => {
    e.preventDefault();
    setTab("explorer");
    loadOccurrences(search);
  };

  const inspectDetail = async (gbifId) => {
    const res = await fetch(`/api/occurrences/${gbifId}`);
    if (res.ok) setSelectedOcc(await res.json());
  };

  const e1Chart = useMemo(() => (bench ? pivotByScale(bench.e1_bulk_load, "throughput_rec_s") : []), [bench]);
  const e2Chart = useMemo(() => (bench ? pivotByScale(bench.e2_point_lookup, "avg_ms") : []), [bench]);
  const e7DiskChart = useMemo(() => (bench ? pivotByScale(bench.e7_resource_usage, "disk_mb") : []), [bench]);

  const e4Chart = useMemo(() => {
    if (!bench) return [];
    const scales = ["300K", "600K", "900K"];
    return scales.map((sc) => {
      const pg = bench.e4_aggregation.find((r) => r.database === "PostgreSQL" && r.scale === sc);
      const mg = bench.e4_aggregation.find((r) => r.database === "MongoDB" && r.scale === sc && r.query === "obs_per_year");
      const ch = bench.e4_aggregation.find((r) => r.database === "ClickHouse" && r.scale === sc && r.query === "obs_per_year");
      return {
        scale: sc,
        PostgreSQL: pg?.avg_ms ?? 0,
        MongoDB: mg?.avg_ms ?? 0,
        ClickHouse: ch?.avg_ms ?? 0,
      };
    });
  }, [bench]);

  const e5Chart = useMemo(() => {
    if (!bench) return [];
    const scales = ["300K", "600K", "900K"];
    return scales.map((sc) => {
      const pg = bench.e5_spatial.find((r) => r.database.startsWith("PostgreSQL") && r.scale === sc);
      const mg = bench.e5_spatial.find((r) => r.database.startsWith("MongoDB") && r.scale === sc && r.query === "radius_50km_yogyakarta");
      return {
        scale: sc,
        PostGIS: pg?.avg_ms ?? 0,
        MongoDB: mg?.avg_ms ?? 0,
      };
    });
  }, [bench]);

  const tooltipStyle = {
    backgroundColor: "#ffffff",
    borderColor: "#dce4d0",
    borderRadius: "10px",
    color: "#16261b",
  };

  const e3Chart = useMemo(() => {
    if (!bench?.e3_filter_taxonomy) return [];
    const scales = ["300K", "600K", "900K"];
    return scales.map((sc) => {
      const pg = bench.e3_filter_taxonomy.find((r) => r.database === "PostgreSQL" && r.scale === sc);
      const mg = bench.e3_filter_taxonomy.find((r) => r.database === "MongoDB" && r.scale === sc);
      const ch = bench.e3_filter_taxonomy.find((r) => r.database === "ClickHouse" && r.scale === sc);
      return {
        scale: sc,
        PostgreSQL: pg?.avg_ms ?? 0,
        MongoDB: mg?.avg_ms ?? 0,
        ClickHouse: ch?.avg_ms ?? 0,
      };
    });
  }, [bench]);

  const e6Chart = useMemo(() => {
    if (!bench?.e6_sync?.length) return [];
    const r = bench.e6_sync[bench.e6_sync.length - 1];
    return [
      { scale: "P50 Lag", "Sync Lag": r.p50_ms },
      { scale: "P95 Lag", "Sync Lag": r.p95_ms },
      { scale: "P99 Lag", "Sync Lag": r.p99_ms },
    ];
  }, [bench]);

  const focusMeta = {
    e1: { code: "E1", title: "Write Throughput", sub: "Records per second across 300K, 600K, and 900K batches", data: e1Chart, type: "bar" },
    e3: { code: "E3", title: "Taxonomy & Year Filter Latency", sub: "Average query duration in ms for taxonomy + year filter", data: e3Chart, type: "bar" },
    e6: { code: "E6", title: "Incremental Sync Lag (1K Events)", sub: "Outbox sync lag (P50, P95, P99 ms) from PostgreSQL to MongoDB & ClickHouse", data: e6Chart, type: "bar" },
  }[focusMetric] || { code: "E1", title: "Write Throughput", sub: "Records per second across 300K, 600K, and 900K batches", data: e1Chart, type: "bar" };

  const renderNavbar = () => (
    <nav className="navbar">
      <div className="brand" style={{ cursor: "pointer" }} onClick={() => setTab("home")}>
        <div className="brand-mark">
          <Leaf size={19} />
        </div>
        <div>
          <h1 className="brand-name">BioTrack</h1>
          <p className="brand-sub">Indonesia Biodiversity Hybrid Storage</p>
        </div>
      </div>

      <div className="nav-links">
        <button className={`nav-item ${tab === "home" ? "active" : ""}`} onClick={() => setTab("home")}>
          <Home size={15} /> Home
        </button>
        <button className={`nav-item ${tab === "benchmark" ? "active" : ""}`} onClick={() => setTab("benchmark")}>
          <BarChart3 size={15} /> Benchmark E1–E8
        </button>
        <button className={`nav-item ${tab === "analytics" ? "active" : ""}`} onClick={() => setTab("analytics")}>
          <Activity size={15} /> Analytics
        </button>
        <button className={`nav-item ${tab === "explorer" ? "active" : ""}`} onClick={() => setTab("explorer")}>
          <Search size={15} /> Explorer
        </button>
        <button className={`nav-item ${tab === "health" ? "active" : ""}`} onClick={() => setTab("health")}>
          <Server size={15} /> Cluster Health
        </button>
      </div>
    </nav>
  );

  const subpageHeaders = {
    benchmark: {
      title: "Benchmark Evaluasi Storage (E1–E8)",
      desc: "Perbandingan terukur PostgreSQL + PostGIS, MongoDB Replica Set, dan ClickHouse Cluster pada skala 300K, 600K, dan 900K.",
    },
    analytics: {
      title: "ClickHouse OLAP Analytics",
      desc: "Agregasi langsung tren observasi tahunan, sebaran provinsi, dan taksonomi teratas dari 900K catatan.",
    },
    explorer: {
      title: "Biodiversity Explorer",
      desc: "Telusuri catatan observasi spesies Indonesia dan inspeksi detail metadata lintas storage.",
    },
    health: {
      title: "Cluster Health & Replication",
      desc: "Status koneksi langsung seluruh node database dalam arsitektur hybrid BioTrack.",
    },
  };

  return (
    <div>
      {tab === "home" ? (
        <section className={`hero-shell snap-section ${heroScrolled ? "is-scrolled" : ""}`}>
          {renderNavbar()}
          <div className="hero-main">
            <div className="hero-copy">
              <div className="hero-tag">
                <Leaf size={12} /> GBIF Indonesia • 900K Records • Polyglot Architecture
              </div>
              <h2 className="hero-title">
                Preserve Nature Data.<br />
                <span>Scale Without Limits.</span>
              </h2>
              <p className="hero-desc">
                Platform eksplorasi keanekaragaman hayati Indonesia dan evaluasi komparatif arsitektur hibrida{" "}
                <strong>PostgreSQL + PostGIS</strong>, <strong>MongoDB Replica Set</strong>, dan{" "}
                <strong>ClickHouse Replicated Cluster</strong>.
              </p>
              <form className="hero-search" onSubmit={handleHeroSearch}>
                <Search size={16} color="#a9c1ad" />
                <input
                  type="text"
                  placeholder="Cari spesies (mis. Passer)..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
                <button type="submit">Explore</button>
              </form>
            </div>
          </div>

          <div className="hero-stats">
            <div className="hero-stat-item">
              <div className="hero-stat-icon"><Zap size={18} /></div>
              <div>
                <div className="hero-stat-val">40,929 rec/s</div>
                <div className="hero-stat-lbl">ClickHouse Bulk Load 900K (E1)</div>
              </div>
            </div>
            <div className="hero-stat-item">
              <div className="hero-stat-icon"><Search size={18} /></div>
              <div>
                <div className="hero-stat-val">3.55 ms</div>
                <div className="hero-stat-lbl">MongoDB Point Lookup 900K (E2)</div>
              </div>
            </div>
            <div className="hero-stat-item">
              <div className="hero-stat-icon"><Activity size={18} /></div>
              <div>
                <div className="hero-stat-val">7.73 ms</div>
                <div className="hero-stat-lbl">ClickHouse OLAP Aggregation (E4)</div>
              </div>
            </div>
            <div className="hero-stat-item">
              <div className="hero-stat-icon"><HardDrive size={18} /></div>
              <div>
                <div className="hero-stat-val">23.44 MB</div>
                <div className="hero-stat-lbl">ClickHouse Disk vs 339 MB Mongo (E7)</div>
              </div>
            </div>
          </div>
        </section>
      ) : (
        <>
          <header className="subpage-bar">{renderNavbar()}</header>
          <div className="subpage-intro">
            <div>
              <h2 className="subpage-title">{subpageHeaders[tab].title}</h2>
              <p className="subpage-desc">{subpageHeaders[tab].desc}</p>
            </div>
            {tab === "benchmark" && (
              <button className="btn-forest" onClick={() => setTab("analytics")}>
                Lihat Live ClickHouse Analytics
              </button>
            )}
          </div>
        </>
      )}

      <main className={tab === "home" ? "home-section-two snap-section" : "page-body"}>
        {tab === "home" && (
          <>
            <div className="editorial-row">
              <div className="panel">
                <div className="panel-head">
                  <div>
                    <h3 className="panel-title">Arsitektur Hybrid Storage BioTrack</h3>
                    <p className="panel-sub">Pembagian peran tiga paradigma basis data berdasarkan karakteristik data GBIF</p>
                  </div>
                </div>

                <div className="arch-grid">
                  <div className="arch-card">
                    <div>
                      <span className="arch-badge" style={{ background: "#e2f0ec", color: DB_COLORS.PostgreSQL }}>
                        Relational &amp; Spatial
                      </span>
                      <h4 style={{ marginTop: 10 }}>PostgreSQL + PostGIS</h4>
                      <p style={{ marginTop: 6 }}>
                        Menjadi Source of Truth untuk skema 3NF (taxa, datasets, occurrences), partisi tahunan, indeks GiST spasial, dan failover HAProxy.
                      </p>
                    </div>
                    <div className="arch-meta">HAProxy • 0% Failover Error</div>
                  </div>

                  <div className="arch-card">
                    <div>
                      <span className="arch-badge" style={{ background: "#e8f2dc", color: DB_COLORS.MongoDB }}>
                        Document Store
                      </span>
                      <h4 style={{ marginTop: 10 }}>MongoDB Replica Set</h4>
                      <p style={{ marginTop: 6 }}>
                        Menampung 25+ atribut metadata observasi yang sparse tanpa null bloat serta indeks 2dsphere pada klaster 3-node rs0.
                      </p>
                    </div>
                    <div className="arch-meta">3.55 ms Point Lookup (900K)</div>
                  </div>

                  <div className="arch-card">
                    <div>
                      <span className="arch-badge" style={{ background: "#faeedb", color: "#a86214" }}>
                        Columnar OLAP
                      </span>
                      <h4 style={{ marginTop: 10 }}>ClickHouse Cluster</h4>
                      <p style={{ marginTop: 6 }}>
                        Engine ReplicatedReplacingMergeTree dengan partisi tahunan untuk agregasi analitik cepat dan kompresi disk kolumnar.
                      </p>
                    </div>
                    <div className="arch-meta">7.73 ms OLAP • 23.44 MB Disk</div>
                  </div>
                </div>
              </div>

              <div className="panel-dark">
                <div>
                  <h3 className="verdict-title">Hybrid Storage Verdict</h3>
                  <p className="verdict-desc">
                    Eksperimen bertingkat 300K, 600K, dan 900K membuktikan tiap mesin memiliki keunggulan spesifik sesuai jenis workload.
                  </p>
                  <div className="verdict-list">
                    <div className="verdict-item">
                      <CheckCircle2 size={17} color="#a8d477" style={{ flexShrink: 0, marginTop: 2 }} />
                      <div><strong>Ingest &amp; Kompresi:</strong> ClickHouse 11x lebih cepat memuat 900K data dan 14x lebih hemat disk dibanding MongoDB.</div>
                    </div>
                    <div className="verdict-item">
                      <CheckCircle2 size={17} color="#a8d477" style={{ flexShrink: 0, marginTop: 2 }} />
                      <div><strong>Point Lookup:</strong> MongoDB &amp; PostgreSQL jauh mengungguli ClickHouse untuk akses record tunggal by gbif_id.</div>
                    </div>
                    <div className="verdict-item">
                      <CheckCircle2 size={17} color="#a8d477" style={{ flexShrink: 0, marginTop: 2 }} />
                      <div><strong>Ketersediaan:</strong> Replikasi WAL + HAProxy menjaga error rate 0% saat node primary dihentikan sementara.</div>
                    </div>
                  </div>
                </div>
                <button className="btn-leaf" onClick={() => setTab("benchmark")}>
                  Lihat Detail Benchmark E1–E8 <ArrowRight size={15} />
                </button>
              </div>
            </div>

            {featured.length > 0 && (
              <div className="species-strip">
                <div className="panel-head" style={{ marginBottom: 12 }}>
                  <div>
                    <h3 className="panel-title">Explore Top Indonesian Species</h3>
                    <p className="panel-sub">Spesies dengan observasi terbanyak di dataset (foto diambil langsung via Wikipedia / GBIF API)</p>
                  </div>
                  <button className="btn-forest" onClick={() => setTab("explorer")}>
                    Buka Explorer
                  </button>
                </div>
                <div className="species-grid">
                  {featured.map((sp) => (
                    <button
                      key={sp.species}
                      className="species-card"
                      onClick={() => {
                        setSearch(sp.species);
                        setTab("explorer");
                        loadOccurrences(sp.species);
                      }}
                    >
                      {sp.image_url ? (
                        <img src={sp.image_url} alt={sp.species} className="species-thumb" loading="lazy" />
                      ) : (
                        <div className="species-thumb-empty"><Leaf size={28} /></div>
                      )}
                      <div className="species-body">
                        <h4 className="species-name">{sp.species}</h4>
                        <div className="species-meta">
                          <span>{sp.kingdom} • {sp.family}</span>
                          <strong>{sp.observations.toLocaleString()}</strong>
                        </div>
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="cta-strip">
              <button className="cta-card" onClick={() => setTab("benchmark")}>
                <div>
                  <h4>Evaluasi Lengkap E1–E8</h4>
                  <p>Grafik throughput, latency, disk, spasial, &amp; HAProxy</p>
                </div>
                <ArrowRight size={18} color="#2b593a" />
              </button>

              <button className="cta-card" onClick={() => setTab("analytics")}>
                <div>
                  <h4>ClickHouse Live Analytics</h4>
                  <p>Tren tahunan, top family, &amp; sebaran provinsi Indonesia</p>
                </div>
                <ArrowRight size={18} color="#2b593a" />
              </button>

              <button className="cta-card" onClick={() => setTab("explorer")}>
                <div>
                  <h4>Biodiversity Explorer</h4>
                  <p>Cari spesies dan inspeksi metadata dokumen MongoDB</p>
                </div>
                <ArrowRight size={18} color="#2b593a" />
              </button>
            </div>
          </>
        )}

        {tab === "benchmark" && (
          <>
            <div className="grid-2">
              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E1</span>
                      <h3 className="panel-title">Write Throughput</h3>
                    </div>
                    <p className="panel-sub">Records per second across 300K, 600K, and 900K batches</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={e1Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} rec/s`} />
                    <Legend />
                    <Bar dataKey="PostgreSQL" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="MongoDB" fill={DB_COLORS.MongoDB} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="ClickHouse" fill={DB_COLORS.ClickHouse} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E2</span>
                      <h3 className="panel-title">Point Lookup Latency</h3>
                    </div>
                    <p className="panel-sub">Average latency (ms) per lookup by gbif_id</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <LineChart data={e2Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} ms`} />
                    <Legend />
                    <Line type="monotone" dataKey="PostgreSQL" stroke={DB_COLORS.PostgreSQL} strokeWidth={2.5} />
                    <Line type="monotone" dataKey="MongoDB" stroke={DB_COLORS.MongoDB} strokeWidth={2.5} />
                    <Line type="monotone" dataKey="ClickHouse" stroke={DB_COLORS.ClickHouse} strokeWidth={2.5} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="grid-2">
              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E3</span>
                      <h3 className="panel-title">Taxonomy &amp; Year Filter Latency</h3>
                    </div>
                    <p className="panel-sub">Average query duration in ms for taxonomy + year filter</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={e3Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} ms`} />
                    <Legend />
                    <Bar dataKey="PostgreSQL" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="MongoDB" fill={DB_COLORS.MongoDB} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="ClickHouse" fill={DB_COLORS.ClickHouse} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E4</span>
                      <h3 className="panel-title">OLAP Aggregation</h3>
                    </div>
                    <p className="panel-sub">obs_per_year avg latency (ms)</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={e4Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} ms`} />
                    <Legend />
                    <Bar dataKey="PostgreSQL" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="MongoDB" fill={DB_COLORS.MongoDB} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="ClickHouse" fill={DB_COLORS.ClickHouse} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="grid-2">
              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E5</span>
                      <h3 className="panel-title">Spatial Radius Filter</h3>
                    </div>
                    <p className="panel-sub">PostGIS GiST vs MongoDB 2dsphere (50km Yogyakarta, ms)</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={e5Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} ms`} />
                    <Legend />
                    <Bar dataKey="PostGIS" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                    <Bar dataKey="MongoDB" fill={DB_COLORS.MongoDB} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <div>
                    <div className="panel-title-wrap">
                      <span className="code-pill">E6</span>
                      <h3 className="panel-title">Incremental Sync Lag (1K Events)</h3>
                    </div>
                    <p className="panel-sub">Outbox sync lag (P50, P95, P99 ms) from PostgreSQL to MongoDB &amp; ClickHouse</p>
                  </div>
                </div>
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={e6Chart}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                    <XAxis dataKey="scale" stroke="#5c7060" />
                    <YAxis stroke="#5c7060" />
                    <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${v} ms`} />
                    <Legend />
                    <Bar dataKey="Sync Lag" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="panel">
              <div className="panel-head">
                <div>
                  <div className="panel-title-wrap">
                    <span className="code-pill">E7</span>
                    <h3 className="panel-title">Storage Footprint</h3>
                  </div>
                  <p className="panel-sub">Total disk usage (MB)</p>
                </div>
              </div>
              <ResponsiveContainer width="100%" height={250}>
                <BarChart data={e7DiskChart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                  <XAxis dataKey="scale" stroke="#5c7060" />
                  <YAxis stroke="#5c7060" />
                  <Tooltip contentStyle={tooltipStyle} />
                  <Legend />
                  <Bar dataKey="PostgreSQL" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                  <Bar dataKey="MongoDB" fill={DB_COLORS.MongoDB} radius={[6, 6, 0, 0]} />
                  <Bar dataKey="ClickHouse" fill={DB_COLORS.ClickHouse} radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>

            {bench && <HAResults rows={bench.e8_ha_failover ?? []} />}
          </>
        )}

        {tab === "analytics" && (
          <div className="grid-2">
            <div className="panel">
              <div className="panel-head">
                <div>
                  <h3 className="panel-title">Tren Observasi per Tahun</h3>
                  <p className="panel-sub">Query agregasi langsung dari ClickHouse cluster</p>
                </div>
              </div>
              <ResponsiveContainer width="100%" height={320}>
                <BarChart data={annual}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                  <XAxis dataKey="year" stroke="#5c7060" />
                  <YAxis stroke="#5c7060" />
                  <Tooltip contentStyle={tooltipStyle} />
                  <Bar dataKey="observations" fill={DB_COLORS.PostgreSQL} radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="panel">
              <div className="panel-head">
                <div>
                  <h3 className="panel-title">Top Provinsi Observasi</h3>
                  <p className="panel-sub">10 wilayah dengan catatan terbanyak</p>
                </div>
              </div>
              <ResponsiveContainer width="100%" height={320}>
                <BarChart data={provinces.slice(0, 10)} layout="vertical">
                  <CartesianGrid strokeDasharray="3 3" stroke="#e4ebd9" />
                  <XAxis type="number" stroke="#5c7060" />
                  <YAxis dataKey="province" type="category" width={145} stroke="#5c7060" fontSize={11} />
                  <Tooltip contentStyle={tooltipStyle} />
                  <Bar dataKey="observations" fill={DB_COLORS.MongoDB} radius={[0, 6, 6, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="panel" style={{ gridColumn: "1 / -1" }}>
              <div className="panel-head">
                <div>
                  <h3 className="panel-title">Top Family Biodiversitas</h3>
                  <p className="panel-sub">Rekap taksonomi teratas pada 900K catatan</p>
                </div>
              </div>
              <table>
                <thead>
                  <tr>
                    <th>Kingdom</th>
                    <th>Family</th>
                    <th>Total Observasi</th>
                  </tr>
                </thead>
                <tbody>
                  {taxonomy.top_families.map((f, i) => (
                    <tr key={i}>
                      <td>{f.kingdom}</td>
                      <td><strong>{f.family}</strong></td>
                      <td>{f.observations.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "explorer" && (
          <div className="panel">
            <div className="panel-head">
              <div>
                <h3 className="panel-title">Biodiversity Explorer</h3>
                <p className="panel-sub">Klik baris observasi untuk melihat detail hybrid dan metadata dokumen</p>
              </div>
            </div>
            <div className="filters">
              <select className="select" value={kingdom} onChange={(e) => setKingdom(e.target.value)}>
                <option value="ALL">Semua Kingdom</option>
                <option value="Animalia">Animalia</option>
                <option value="Plantae">Plantae</option>
                <option value="Fungi">Fungi</option>
                <option value="Chromista">Chromista</option>
              </select>
              <input className="input" placeholder="Tahun (mis. 2024)" value={year} onChange={(e) => setYear(e.target.value)} style={{ width: 150 }} />
              <input className="input" placeholder="Cari scientific name..." value={search} onChange={(e) => setSearch(e.target.value)} style={{ minWidth: 260 }} />
              <button className="btn-forest" onClick={() => loadOccurrences()}>{loadingOcc ? "Memuat..." : "Terapkan Filter"}</button>
            </div>

            <div className="species-grid">
              {occList.map((o) => (
                <button
                  key={o.gbif_id}
                  className="species-card"
                  onClick={() => inspectDetail(o.gbif_id)}
                >
                  {o.image_url ? (
                    <img src={o.image_url} alt={o.scientific_name} className="species-thumb" loading="lazy" />
                  ) : (
                    <div className="species-thumb-empty" style={{ flexDirection: "column", gap: 6, fontSize: "0.76rem" }}>
                      <Leaf size={24} />
                      <span>Tidak ada foto di GBIF</span>
                    </div>
                  )}
                  <div className="species-body">
                    <h4 className="species-name">{o.species || o.scientific_name}</h4>
                    <div className="species-meta" style={{ marginBottom: 4 }}>
                      <span>{o.kingdom} • {o.family || "-"}</span>
                      <span>{o.event_year}</span>
                    </div>
                    <div className="species-meta">
                      <span>{o.state_province || "Indonesia"}</span>
                      <span>#{o.gbif_id}</span>
                    </div>
                  </div>
                </button>
              ))}
            </div>

            {selectedOcc && (
              <div className="modal-backdrop" onClick={() => setSelectedOcc(null)}>
                <div className="modal-dialog" onClick={(e) => e.stopPropagation()}>
                  <div className="modal-header">
                    <div>
                      <h3 className="panel-title">
                        <em>{selectedOcc.core.scientific_name}</em>
                      </h3>
                      <p className="panel-sub">
                        GBIF #{selectedOcc.core.gbif_id} • {selectedOcc.core.state_province || "Indonesia"} • {selectedOcc.core.event_date}
                      </p>
                    </div>
                    <button className="modal-close" onClick={() => setSelectedOcc(null)} aria-label="Tutup">×</button>
                  </div>

                  <div className="detail-grid">
                    <div>
                      {selectedOcc.media?.image_url ? (
                        <img
                          src={selectedOcc.media.image_url}
                          alt={selectedOcc.core.scientific_name}
                          className="detail-photo"
                        />
                      ) : (
                        <div className="species-thumb-empty" style={{ height: 210, borderRadius: 12, flexDirection: "column", gap: 8, fontSize: "0.82rem" }}>
                          <Leaf size={30} />
                          <span>Tidak ada foto dari GBIF</span>
                        </div>
                      )}
                      <p className="panel-sub" style={{ marginTop: 8 }}>
                        Sumber foto: {selectedOcc.media?.media_source || "Tidak tersedia di GBIF / Wikipedia"}
                      </p>
                      {selectedOcc.media?.summary && (
                        <p className="detail-summary">{selectedOcc.media.summary}</p>
                      )}
                    </div>
                    <div>
                      <strong>Detail Hybrid (Core: {selectedOcc.source_core} • Metadata MongoDB: {selectedOcc.mongodb_metadata ? "Tersedia" : "Offline / Kosong"})</strong>
                      <pre>{JSON.stringify({ core: selectedOcc.core, mongodb_metadata: selectedOcc.mongodb_metadata }, null, 2)}</pre>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "health" && (
          <div className="grid-4">
            {health && Object.entries(health).map(([name, info]) => (
              <div className="panel" key={name}>
                <div className="panel-head" style={{ marginBottom: 8 }}>
                  <span style={{ fontWeight: 600, fontSize: "0.95rem" }}>
                    <Database size={15} style={{ marginRight: 6, verticalAlign: "middle" }} />{name}
                  </span>
                  <span className={`badge ${info.status === "healthy" ? "ok" : "off"}`}>
                    {info.status}
                  </span>
                </div>
                <div className="health-val">{info.rows !== undefined ? info.rows.toLocaleString() : "-"}</div>
                <div className="panel-sub">{info.rows !== undefined ? "Total records aktif" : (info.detail || "Tidak terhubung")}</div>
              </div>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
