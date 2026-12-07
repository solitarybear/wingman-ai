import React, { useState } from 'react';
import { useQuery, useMutation } from '@tanstack/react-query';
import { Search, Columns, ChevronDown, ChevronRight } from 'lucide-react';
import { api } from '../services/api';
import { Header } from '../components/Header';

const MODES = ['bm25', 'dense', 'hybrid', 'hybrid_rerank'] as const;
type Mode = (typeof MODES)[number];

const MODE_SHORT: Record<Mode, string> = {
  bm25: 'BM25',
  dense: 'Dense',
  hybrid: 'Hybrid (RRF)',
  hybrid_rerank: 'Hybrid + Rerank',
};

const SAMPLE_QUERIES: { label: string; query: string }[] = [
  { label: 'Exact Postgres error', query: 'psycopg2.OperationalError: FATAL: sorry, too many clients already' },
  { label: 'Paraphrased pool log', query: 'OrderRepository.create failed: could not obtain a database session within 2.5s (waiters=42)' },
  { label: 'Metric description', query: 'payment-service cpu 19%, memory 30%, db connections normal, but p95 latency 3800ms and timeout rate 35%' },
  { label: 'Deploy regression', query: "jwt.exceptions.InvalidKeyError: secret key must not be None (build 2.4.1)" },
  { label: 'On-call symptom', query: 'customers see processing for minutes, confirmation emails delayed, support volume up' },
];

const DOC_TYPE_STYLE: Record<string, string> = {
  runbook: 'text-status-sage border-status-sage/30',
  postmortem: 'text-status-amber border-status-amber/30',
  error_code: 'text-text-secondary border-border-strong',
};

const pct = (x?: number | null) => (x === undefined || x === null ? '—' : `${(x * 100).toFixed(1)}%`);
const f3 = (x?: number | null) => (x === undefined || x === null ? '—' : x.toFixed(3));

const HitCard: React.FC<{ hit: any; compact?: boolean }> = ({ hit, compact }) => {
  const [open, setOpen] = useState(false);
  return (
    <div className="p-3 bg-bg-raised border border-border-subtle rounded-sm text-xs space-y-1.5">
      <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-text-muted">#{hit.rank}</span>
          <span className="text-text-primary font-medium truncate">{hit.chunk_id}</span>
        </div>
        <span className={`px-1.5 py-0.5 rounded-sm border text-[9px] uppercase shrink-0 ${DOC_TYPE_STYLE[hit.doc_type] || ''}`}>
          {hit.doc_type?.replace('_', ' ')}
        </span>
      </div>
      <div className="text-text-secondary font-medium">{hit.title} — {hit.section}</div>
      {!compact && (
        <>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-[10px] font-mono text-text-muted">
            <span>fault: <span className="text-text-secondary">{hit.fault_type}</span></span>
            <span>bm25 rank: {hit.bm25_rank ?? '—'}</span>
            <span>dense rank: {hit.dense_rank ?? '—'}</span>
            {hit.dense_score !== null && hit.dense_score !== undefined && <span>cos: {hit.dense_score.toFixed(3)}</span>}
            {hit.rerank_score !== null && hit.rerank_score !== undefined && <span>rerank: {hit.rerank_score.toFixed(2)}</span>}
          </div>
          <button onClick={() => setOpen(!open)} className="flex items-center gap-1 text-[10px] text-text-muted hover:text-text-secondary">
            {open ? <ChevronDown size={11} /> : <ChevronRight size={11} />} passage
          </button>
          {open && <p className="text-[11px] text-text-secondary leading-relaxed whitespace-pre-wrap">{hit.content}</p>}
        </>
      )}
    </div>
  );
};

const DiagnosisBar: React.FC<{ diagnosis: any }> = ({ diagnosis }) => {
  if (!diagnosis?.votes || Object.keys(diagnosis.votes).length === 0) return null;
  return (
    <div className="space-y-1.5">
      <span className="text-[10px] uppercase text-text-muted font-mono">Retrieval-grounded fault vote (rank-weighted)</span>
      {Object.entries(diagnosis.votes).map(([fault, share]: [string, any]) => (
        <div key={fault} className="flex items-center gap-2 text-[11px] font-mono">
          <span className="w-44 truncate text-text-secondary">{fault}</span>
          <div className="flex-1 h-1.5 bg-bg-app rounded-sm overflow-hidden">
            <div className="h-full bg-text-secondary" style={{ width: `${share * 100}%` }} />
          </div>
          <span className="w-12 text-right text-text-muted">{pct(share)}</span>
        </div>
      ))}
    </div>
  );
};

const Table: React.FC<{ head: string[]; rows: (string | number)[][]; bestCols?: number[] }> = ({ head, rows, bestCols = [] }) => {
  const best: Record<number, number> = {};
  bestCols.forEach((c) => {
    const vals = rows.map((r) => parseFloat(String(r[c]).replace('%', ''))).filter((v) => !isNaN(v));
    if (vals.length) best[c] = Math.max(...vals);
  });
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[11px] font-mono">
        <thead>
          <tr className="text-text-muted text-[10px] uppercase border-b border-border-subtle">
            {head.map((h, i) => (
              <th key={h} className={`py-2 px-2 font-normal ${i === 0 ? 'text-left' : 'text-right'}`}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri} className="border-b border-border-subtle/60">
              {r.map((cell, ci) => {
                const isBest = best[ci] !== undefined && parseFloat(String(cell).replace('%', '')) === best[ci];
                return (
                  <td key={ci} className={`py-1.5 px-2 ${ci === 0 ? 'text-left text-text-secondary' : 'text-right'} ${isBest ? 'text-status-sage font-medium' : 'text-text-primary'}`}>
                    {cell}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

const Section: React.FC<{ title: string; note?: string; children: React.ReactNode; collapsible?: boolean }> = ({ title, note, children, collapsible }) => {
  const [open, setOpen] = useState(!collapsible);
  return (
    <section className="border border-border-subtle bg-bg-surface rounded-sm p-5 space-y-3">
      <button
        className="w-full flex items-center justify-between pb-2 border-b border-border-subtle text-left"
        onClick={() => collapsible && setOpen(!open)}
      >
        <span className="text-xs font-medium text-text-primary uppercase tracking-wider font-mono">{title}</span>
        {collapsible && (open ? <ChevronDown size={14} className="text-text-muted" /> : <ChevronRight size={14} className="text-text-muted" />)}
      </button>
      {note && open && <p className="text-[11px] text-text-muted leading-relaxed">{note}</p>}
      {open && children}
    </section>
  );
};

export const KnowledgePage: React.FC = () => {
  const [query, setQuery] = useState(SAMPLE_QUERIES[1].query);
  const [mode, setMode] = useState<Mode>('hybrid');
  const [compare, setCompare] = useState<Record<string, any> | null>(null);

  const { data: status } = useQuery({ queryKey: ['retrieval-status'], queryFn: api.getRetrievalStatus, refetchInterval: 15000 });
  const { data: evaluation, error: evalError } = useQuery({ queryKey: ['retrieval-eval'], queryFn: api.getRetrievalEvaluation, retry: false });

  const search = useMutation({ mutationFn: () => api.searchKnowledge(query, mode, 5) });
  const compareAll = useMutation({
    mutationFn: async () => {
      const entries = await Promise.all(MODES.map(async (m) => [m, await api.searchKnowledge(query, m, 5)] as const));
      return Object.fromEntries(entries);
    },
    onSuccess: (d) => setCompare(d),
  });

  const runSearch = () => {
    setCompare(null);
    search.mutate();
  };

  const ev = evaluation;
  const e2e = ev?.end_to_end?.table;
  const modesAvailable: string[] = status?.available_modes || [];

  return (
    <div className="flex-1 flex flex-col font-sans">
      <Header title="Knowledge Retrieval" subtitle="Hybrid RAG over runbooks, postmortems and error-code references" />

      <div className="p-6 space-y-6 max-w-7xl mx-auto w-full">
        {/* Index status strip */}
        <section className="grid grid-cols-2 md:grid-cols-5 gap-3 text-xs font-mono">
          {[
            ['Corpus', status ? `${status.corpus.documents} docs / ${status.corpus.chunks} chunks` : '…'],
            ['Vector store', status?.vector_store ?? '…'],
            ['Embedding (ONNX)', status?.embedding_model ?? 'unavailable'],
            ['Reranker', status?.reranker ?? 'disabled'],
            ['Index state', status ? `${status.status}${status.load_seconds ? ` · ${status.load_seconds}s` : ''}` : '…'],
          ].map(([k, v]) => (
            <div key={k} className="p-3 bg-bg-surface border border-border-subtle rounded-sm">
              <span className="text-[10px] uppercase text-text-muted block">{k}</span>
              <span className="text-[11.5px] text-text-primary mt-1 block truncate" title={String(v)}>{v}</span>
            </div>
          ))}
        </section>
        {status?.notes?.length > 0 && (
          <div className="text-[11px] font-mono text-status-amber border border-status-amber/30 rounded-sm p-2">{status.notes.join(' ')}</div>
        )}

        {/* Search playground */}
        <Section title="Search Playground" note="Paste a raw log line, a metric description or a symptom — the same kinds of queries the investigation agent builds from evidence.">
          <div className="flex flex-wrap gap-1.5">
            {SAMPLE_QUERIES.map((s) => (
              <button
                key={s.label}
                onClick={() => setQuery(s.query)}
                className="px-2 py-0.5 rounded-sm border border-border-subtle text-[10.5px] text-text-muted hover:text-text-primary hover:border-border-strong"
              >
                {s.label}
              </button>
            ))}
          </div>
          <textarea
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            rows={2}
            maxLength={2000}
            className="w-full bg-bg-app border border-border-subtle rounded-sm p-2 text-xs font-mono text-text-primary focus:outline-none focus:border-border-strong"
          />
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-sm border border-border-subtle overflow-hidden">
              {MODES.map((m) => (
                <button
                  key={m}
                  disabled={modesAvailable.length > 0 && !modesAvailable.includes(m)}
                  onClick={() => setMode(m)}
                  className={`px-2.5 py-1 text-[11px] ${mode === m ? 'bg-bg-hover text-text-primary' : 'text-text-muted hover:text-text-secondary'} disabled:opacity-30`}
                >
                  {MODE_SHORT[m]}
                </button>
              ))}
            </div>
            <button
              onClick={runSearch}
              disabled={!query.trim() || search.isPending}
              className="flex items-center gap-1.5 px-3 py-1 rounded-sm bg-text-primary text-bg-app text-xs font-medium hover:bg-white disabled:opacity-50"
            >
              <Search size={12} /> {search.isPending ? 'Searching…' : 'Search'}
            </button>
            <button
              onClick={() => compareAll.mutate()}
              disabled={!query.trim() || compareAll.isPending}
              className="flex items-center gap-1.5 px-3 py-1 rounded-sm border border-border-strong text-text-primary text-xs hover:bg-bg-hover disabled:opacity-50"
            >
              <Columns size={12} /> {compareAll.isPending ? 'Comparing…' : 'Compare all modes'}
            </button>
          </div>

          {(search.error || compareAll.error) && (
            <div className="text-[11px] text-status-critical font-mono">{String((search.error || compareAll.error) as Error)}</div>
          )}

          {compare ? (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
              {MODES.map((m) => (
                <div key={m} className="space-y-2">
                  <div className="flex items-center justify-between text-[11px] font-mono">
                    <span className="text-text-primary">{MODE_SHORT[m]}</span>
                    <span className="text-text-muted">{compare[m]?.latency_ms} ms</span>
                  </div>
                  {compare[m]?.mode_used !== m && (
                    <div className="text-[10px] text-status-amber font-mono">fell back to {compare[m]?.mode_used}</div>
                  )}
                  {(compare[m]?.hits || []).map((h: any) => <HitCard key={h.chunk_id} hit={h} compact />)}
                </div>
              ))}
            </div>
          ) : search.data ? (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <div className="lg:col-span-2 space-y-2">
                <div className="text-[11px] font-mono text-text-muted">
                  mode used: <span className="text-text-secondary">{search.data.mode_used}</span> · {search.data.latency_ms} ms
                </div>
                {search.data.hits.map((h: any) => <HitCard key={h.chunk_id} hit={h} />)}
              </div>
              <div className="p-3 bg-bg-raised border border-border-subtle rounded-sm h-fit">
                <DiagnosisBar diagnosis={search.data.diagnosis} />
              </div>
            </div>
          ) : null}
        </Section>

        {/* Evaluation */}
        {evalError ? (
          <Section title="Retrieval Evaluation">
            <p className="text-[11px] text-text-muted font-mono">No benchmark results yet. Run <code>python -m benchmarks.benchmark_retrieval</code>.</p>
          </Section>
        ) : ev ? (
          <>
            <Section
              title="Retrieval Evaluation — Headline"
              note={`${ev.meta.eval_queries} labelled queries (${ev.meta.eval_labels} relevant chunk labels) over ${ev.meta.corpus.chunks} chunks. End-to-end: ${ev.end_to_end?.n_incidents ?? '—'} seeded simulator incidents, diagnosis by rank-weighted vote of retrieved chunks (no classifier). Generated ${ev.meta.generated_at} · store: ${ev.meta.vector_store}.`}
            >
              <Table
                head={['Retriever', 'Recall@3', 'MRR@10', 'Hit@3', 'nDCG@10', 'E2E acc. (full)', 'E2E acc. (1 log line)', 'E2E acc. (metrics only)', 'p50']}
                bestCols={[1, 2, 3, 4, 5, 6, 7]}
                rows={MODES.map((m) => {
                  const o = ev.retrieval[m].overall;
                  return [
                    ev.mode_labels?.[m] || m,
                    f3(o['recall@3']),
                    f3(o['mrr@10']),
                    f3(o['hit@3']),
                    f3(o['ndcg@10']),
                    pct(e2e?.full?.concat?.[m]?.root_cause_accuracy),
                    pct(e2e?.single_log?.concat?.[m]?.root_cause_accuracy),
                    pct(e2e?.metrics_only?.concat?.[m]?.root_cause_accuracy),
                    `${ev.retrieval[m].latency_ms.p50} ms`,
                  ];
                })}
              />
            </Section>

            <Section title="By Query Type (Recall@3 / MRR@10)" note="Where each retriever wins: exact error strings, paraphrased logs with no lexical overlap, metric descriptions, and on-call symptom descriptions.">
              <Table
                head={['Query type', 'n', ...MODES.map((m) => MODE_SHORT[m])]}
                rows={Object.keys(ev.retrieval.bm25.by_query_type).map((t) => [
                  t,
                  ev.retrieval.bm25.by_query_type[t].n,
                  ...MODES.map((m) => {
                    const b = ev.retrieval[m].by_query_type[t];
                    return `${b['recall@3'].toFixed(2)} / ${b['mrr@10'].toFixed(2)}`;
                  }),
                ])}
              />
            </Section>

            {e2e && (
              <Section title="End-to-End Root-Cause Accuracy" note="Evidence condition × query strategy. 'multi' runs one sub-query per evidence item and fuses them with RRF.">
                <Table
                  head={['Evidence', 'Strategy', ...MODES.map((m) => MODE_SHORT[m])]}
                  rows={Object.entries(e2e).flatMap(([cond, byStrat]: [string, any]) =>
                    Object.entries(byStrat).map(([strat, byMode]: [string, any]) => [
                      cond,
                      strat,
                      ...MODES.map((m) => pct(byMode[m]?.root_cause_accuracy)),
                    ]),
                  )}
                />
              </Section>
            )}

            {ev.ablations && (
              <Section title="Ablations" collapsible note="Embedding model, BGE query instruction, BM25 tokenizer, RRF constant, fusion method, reranker model and depth.">
                <div className="space-y-5">
                  <Table
                    head={['Embedding model', 'dim', 'Dense R@3', 'Dense MRR', 'Hybrid R@3', 'Hybrid MRR']}
                    bestCols={[2, 3, 4, 5]}
                    rows={Object.entries(ev.ablations.embedding_models)
                      .filter(([, r]: [string, any]) => !r.error)
                      .map(([k, r]: [string, any]) => [k, r.dim, f3(r.dense['recall@3']), f3(r.dense['mrr@10']), f3(r.hybrid['recall@3']), f3(r.hybrid['mrr@10'])])}
                  />
                  {(['bm25_tokenizer', 'fusion_method', 'rrf_k', 'reranker_models', 'rerank_depth', 'rerank_candidate_source'] as const).map((key) =>
                    ev.ablations[key] ? (
                      <Table
                        key={key}
                        head={[key.replace(/_/g, ' '), 'Recall@3', 'Hit@3', 'MRR@10', 'nDCG@10', 'p50']}
                        bestCols={[1, 2, 3, 4]}
                        rows={Object.entries(ev.ablations[key])
                          .filter(([, r]: [string, any]) => !r.error)
                          .map(([k, r]: [string, any]) => [k, f3(r['recall@3']), f3(r['hit@3']), f3(r['mrr@10']), f3(r['ndcg@10']), `${r.latency_p50_ms} ms`])}
                      />
                    ) : null,
                  )}
                </div>
              </Section>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
};
