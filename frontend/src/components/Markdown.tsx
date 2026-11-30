import { Fragment, type ReactNode } from "react";

/** Minimal Markdown for the backend's reports (styled for the light "paper" card): headings, bullets, tables, **bold** and `code`. Text only
 * (no HTML injection): every line is rendered as React text nodes. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <b key={i}>{part.slice(2, -2)}</b>;
    if (part.startsWith("`") && part.endsWith("`"))
      return <code key={i} className="border border-paper-line bg-white px-1 font-mono text-[12px] text-brand-ink">{part.slice(1, -1)}</code>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        if (!/^\|[-\s|]+\|$/.test(lines[i])) rows.push(lines[i].split("|").slice(1, -1).map((c) => c.trim()));
        i++;
      }
      i--;
      out.push(
        <div key={i} className="my-3 overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead><tr>{rows[0]?.map((c, j) => <th key={j} className="border-b border-paper-fg/30 px-2 py-1.5 text-left font-mono text-[10px] uppercase tracking-wider text-paper-body">{c}</th>)}</tr></thead>
            <tbody>{rows.slice(1).map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j} className="border-b border-paper-line px-2 py-1.5 text-paper-fg">{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
    } else if (l.startsWith("# ")) out.push(<h2 key={i} className="mt-1 font-display text-[26px] font-normal leading-tight tracking-[-0.02em] text-paper-fg">{l.slice(2)}</h2>);
    else if (l.startsWith("## ")) out.push(<h3 key={i} className="mt-8 flex items-center gap-2 border-b border-paper-line pb-2 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-brand-ink"><span className="size-1.5 bg-brand-ink" aria-hidden />{l.slice(3)}</h3>);
    else if (l.startsWith("- ")) out.push(<li key={i} className="ml-5 list-square py-0.5 text-sm leading-relaxed">{inline(l.slice(2))}</li>);
    else if (l.trim()) out.push(<p key={i} className="my-2 text-sm leading-relaxed">{inline(l)}</p>);
  }
  return <div>{out}</div>;
}
