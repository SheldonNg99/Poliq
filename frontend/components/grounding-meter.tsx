"use client";

import { Check, X } from "lucide-react";
import type { GroundingScore } from "@/lib/api";

export function GroundingMeter({ scores }: { scores: GroundingScore[] }) {
  if (!scores.length) {
    return <div className="text-2xs text-subtle">No grounding scores yet.</div>;
  }
  return (
    <div className="rounded-sm border border-line bg-surface-2 overflow-hidden">
      <table className="w-full text-2xs">
        <thead>
          <tr className="text-left text-subtle bg-surface-2">
            <th className="px-3 py-1.5 font-medium">Marker</th>
            <th className="px-3 py-1.5 font-medium">Entailment</th>
            <th className="px-3 py-1.5 font-medium">Grounded</th>
          </tr>
        </thead>
        <tbody>
          {scores.map((s, i) => (
            <tr key={i} className="border-t border-line">
              <td className="px-3 py-1.5 font-mono text-ink">{s.marker}</td>
              <td className="px-3 py-1.5 font-mono">
                <div className="flex items-center gap-2">
                  <span className="text-ink w-8">{s.entailment.toFixed(2)}</span>
                  <div className="flex-1 h-1 rounded-full bg-surface-2 overflow-hidden max-w-[80px]">
                    <div
                      className="h-full bg-accent"
                      style={{ width: `${s.entailment * 100}%` }}
                    />
                  </div>
                </div>
              </td>
              <td className="px-3 py-1.5">
                {s.grounded ? (
                  <Check className="h-3 w-3 text-success" />
                ) : (
                  <X className="h-3 w-3 text-danger" />
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
