"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Target,
  Search,
  Trophy,
  ShieldCheck,
  GitCommit,
  TrendingUp,
} from "lucide-react";
import { fetchEvalHistory, fetchLatestEval, type EvalRunOut } from "@/lib/api";
import { Card, CardHeader, CardBody } from "@/components/ui/card";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

/**
 * Chart series colors, read from the theme tokens rather than repeated literals.
 * Recharts paints into SVG attributes, where a CSS variable is a valid color, so
 * the palette stays in globals.css with everything else. Four hues drawn only from
 * the status and accent tokens, and no gradient fills: each area is the series
 * color at a low flat opacity.
 */
const SERIES = {
  P5: "rgb(var(--accent))",
  R5: "rgb(var(--success))",
  MRR: "rgb(var(--muted))",
  FAITH: "rgb(var(--warning))",
} as const;

export function EvalDashboard() {
  const [latest, setLatest] = useState<EvalRunOut | null>(null);
  const [history, setHistory] = useState<EvalRunOut[]>([]);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const [l, h] = await Promise.all([fetchLatestEval(), fetchEvalHistory(20)]);
        setLatest(l);
        setHistory(h);
      } catch (e) {
        setErr((e as Error).message);
      }
    })();
  }, []);

  const series = useMemo(() => {
    const reversed = [...history].reverse();
    return reversed.map((r) => ({
      date: new Date(r.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" }),
      "P@5": Number(r.metrics.precision_at_5.toFixed(3)),
      "R@5": Number(r.metrics.recall_at_5.toFixed(3)),
      MRR: Number(r.metrics.mrr.toFixed(3)),
      Faith: Number(r.metrics.faithfulness.toFixed(3)),
    }));
  }, [history]);

  if (err) return <div className="p-6 text-danger">Failed: {err}</div>;
  if (!latest) {
    return (
      <div className="p-6 text-subtle">
        No eval runs yet. Run <code className="text-accent">make eval</code>.
      </div>
    );
  }

  const m = latest.metrics;
  const first = history[history.length - 1]?.metrics;
  const deltaP = first ? ((m.precision_at_5 - first.precision_at_5) / first.precision_at_5) * 100 : 0;
  const deltaR = first ? ((m.recall_at_5 - first.recall_at_5) / first.recall_at_5) * 100 : 0;
  const deltaM = first ? ((m.mrr - first.mrr) / first.mrr) * 100 : 0;
  const deltaF = first ? ((m.faithfulness - first.faithfulness) / first.faithfulness) * 100 : 0;

  return (
    <div className="px-6 py-8 max-w-6xl mx-auto w-full space-y-6 animate-slide-up">
      <div className="flex items-end justify-between gap-4">
        <div>
          <div className="text-2xs uppercase tracking-[0.18em] text-subtle">Experiment log</div>
          <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-ink">Retrieval & generation</h1>
          <p className="text-sm text-muted mt-2 max-w-lg">
            {history.length} most recent runs · evaluated on a fixed {m.n}-question test set ·
            latest commit{" "}
            <code className="text-accent">{latest.git_sha ?? "—"}</code>
          </p>
        </div>
        <div className="inline-flex items-center gap-1.5 rounded-sm bg-success/10 text-success px-2.5 py-1 text-2xs">
          <TrendingUp className="h-3 w-3" />
          +{deltaF.toFixed(1)}% faithfulness · +{deltaP.toFixed(1)}% precision
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <EvalMetric icon={<Target className="h-3.5 w-3.5" />} label="Precision @5"  value={m.precision_at_5} delta={deltaP} color={SERIES.P5} />
        <EvalMetric icon={<Search className="h-3.5 w-3.5" />} label="Recall @5"     value={m.recall_at_5}    delta={deltaR} color={SERIES.R5} />
        <EvalMetric icon={<Trophy className="h-3.5 w-3.5" />} label="MRR"            value={m.mrr}            delta={deltaM} color={SERIES.MRR} />
        <EvalMetric icon={<ShieldCheck className="h-3.5 w-3.5" />} label="Faithfulness" value={m.faithfulness} delta={deltaF} color={SERIES.FAITH} />
      </div>

      <Card>
        <CardHeader
          title="Metric progression"
          subtitle={`Progression across ${history.length} runs`}
        />
        <CardBody>
          <ResponsiveContainer width="100%" height={280}>
            <AreaChart data={series} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
              <CartesianGrid stroke="rgb(var(--border))" vertical={false} />
              <XAxis dataKey="date" stroke="rgb(var(--subtle))" fontSize={11} tickLine={false} axisLine={false} tickMargin={8} />
              <YAxis stroke="rgb(var(--subtle))" fontSize={11} tickLine={false} axisLine={false} tickMargin={4} width={48} />
              <Tooltip
                contentStyle={{
                  background: "rgb(var(--surface))",
                  border: "1px solid rgb(var(--border))",
                  borderRadius: 2,
                  fontSize: 12,
                  color: "rgb(var(--text))",
                }}
                cursor={{ stroke: "rgb(var(--border-strong))", strokeWidth: 1 }}
              />
              {[
                { k: "P@5",   c: SERIES.P5 },
                { k: "R@5",   c: SERIES.R5 },
                { k: "MRR",   c: SERIES.MRR },
                { k: "Faith", c: SERIES.FAITH },
              ].map((s) => (
                <Area
                  key={s.k}
                  type="monotone"
                  dataKey={s.k}
                  stroke={s.c}
                  strokeWidth={1.5}
                  fill={s.c}
                  fillOpacity={0.07}
                  isAnimationActive={false}
                />
              ))}
            </AreaChart>
          </ResponsiveContainer>
          <div className="mt-3 flex flex-wrap gap-4 text-2xs text-subtle">
            <Legend color={SERIES.P5} label="Precision @5" />
            <Legend color={SERIES.R5} label="Recall @5" />
            <Legend color={SERIES.MRR} label="MRR" />
            <Legend color={SERIES.FAITH} label="Faithfulness" />
          </div>
        </CardBody>
      </Card>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader title="RAGAS benchmark" subtitle="Latest run, independent harness" />
          <CardBody className="grid grid-cols-2 gap-3">
            <RagasCell label="Context Precision" value={m.ragas_context_precision} />
            <RagasCell label="Context Recall"    value={m.ragas_context_recall} />
            <RagasCell label="Answer Relevancy"  value={m.ragas_answer_relevancy} />
            <RagasCell label="Faithfulness"      value={m.ragas_faithfulness} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader
            title="Run history"
            subtitle={`${history.length} most recent runs`}
          />
          <div className="px-3 pb-3 space-y-1 max-h-[340px] overflow-y-auto">
            {history.slice(0, 8).map((r) => (
              <div key={r.id} className="flex items-center gap-3 rounded-sm px-2 py-1.5 hover:bg-surface-2">
                <GitCommit className="h-3.5 w-3.5 text-subtle" />
                <div className="flex-1 min-w-0">
                  <div className="text-xs font-mono text-ink truncate">{r.git_sha ?? "—"}</div>
                  <div className="text-2xs text-subtle">{new Date(r.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</div>
                </div>
                <span className="text-2xs font-mono text-accent w-12 text-right">{r.metrics.precision_at_5.toFixed(3)}</span>
                <span className="text-2xs font-mono text-success w-12 text-right">{r.metrics.recall_at_5.toFixed(3)}</span>
                <span className="text-2xs font-mono text-warning w-12 text-right">{r.metrics.faithfulness.toFixed(3)}</span>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
}

function Legend({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="h-2 w-2 rounded-full" style={{ background: color }} />
      <span className="text-muted">{label}</span>
    </span>
  );
}

function EvalMetric({ icon, label, value, delta, color }: { icon: React.ReactNode; label: string; value: number; delta: number; color: string }) {
  const positive = delta > 0.5;
  return (
    <div className="rounded-sm border border-line bg-surface px-5 py-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-2xs uppercase tracking-[0.15em] text-subtle">
          <span style={{ color }}>{icon}</span> {label}
        </div>
        <span className={`text-2xs font-medium ${positive ? "text-success" : "text-danger"}`}>
          {positive ? "+" : ""}{delta.toFixed(1)}%
        </span>
      </div>
      <div className="mt-2 font-serif text-3xl font-medium tabular-nums">{value.toFixed(3)}</div>
    </div>
  );
}

function RagasCell({ label, value }: { label: string; value: number | null }) {
  if (value == null) return (
    <div className="rounded-sm border border-line bg-surface-2 p-3">
      <div className="text-2xs uppercase tracking-[0.15em] text-subtle">{label}</div>
      <div className="text-lg font-mono mt-1 text-subtle">—</div>
    </div>
  );
  const pct = value * 100;
  const color = value > 0.9 ? "rgb(var(--success))" : value > 0.75 ? "rgb(var(--warning))" : "rgb(var(--error))";
  return (
    <div className="rounded-sm border border-line bg-surface-2 p-3">
      <div className="text-2xs uppercase tracking-[0.15em] text-subtle">{label}</div>
      <div className="font-serif text-2xl font-medium mt-1 tabular-nums">{value.toFixed(3)}</div>
      <div className="mt-2 h-1 rounded-full bg-surface-2 overflow-hidden">
        <div className="h-full transition-all" style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}
