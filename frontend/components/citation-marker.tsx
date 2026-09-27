"use client";

import * as Popover from "@radix-ui/react-popover";
import type { CitationOut } from "@/lib/api";

type Props = {
  marker: string;
  citation: CitationOut | undefined;
};

export function CitationMarker({ marker, citation }: Props) {
  if (!citation) {
    return (
      <span className="citation-marker bg-danger/10 text-danger" title="Unresolved citation">
        [{marker}]
      </span>
    );
  }
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button className="citation-marker">[{marker}]</button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          sideOffset={6}
          className="z-50 max-w-md rounded-sm border border-line-strong bg-surface p-3 text-sm shadow-lift"
        >
          <div className="text-xs uppercase tracking-wider text-subtle mb-1">
            {citation.arxiv_id ? `arXiv:${citation.arxiv_id}` : "uploaded document"}
          </div>
          <div className="font-medium mb-1 text-ink">{citation.paper_title}</div>
          {citation.section ? (
            <div className="text-xs text-muted mb-2 italic">
              section: {citation.section}
            </div>
          ) : null}
          <div className="text-muted text-sm leading-relaxed line-clamp-6">
            {citation.content}
          </div>
          {/* Only arXiv-seeded documents have a canonical page to link to. */}
          {citation.arxiv_id ? (
            <a
              href={`https://arxiv.org/abs/${citation.arxiv_id}`}
              target="_blank"
              rel="noreferrer"
              className="mt-2 inline-block text-xs text-accent hover:underline"
            >
              Open on arXiv →
            </a>
          ) : null}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
