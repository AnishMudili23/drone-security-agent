import { useMutation } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { CornerDownLeft, Wrench } from "lucide-react";
import { useState, type FormEvent } from "react";
import { api, errorText, type AskAnswer } from "@/api/client";
import { Tag } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { PageHeader } from "@/components/ui/typography";
import { cn } from "@/lib/cn";

type Turn = { q: string; a?: AskAnswer; error?: string };

const EXAMPLES = [
  "How many times did the blue Ford F150 enter today?",
  "Why did your system classify the 02:30 event as suspicious?",
  "Did the drone respond to the fence intrusion?",
  "Were there any suspicious activities after midnight?",
  "Was there a motorcycle?",
];

export function Assistant() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const ask = useMutation({
    mutationFn: api.ask,
    onSuccess: (a, question) => setTurns((t) => t.map((x) => (x.q === question && !x.a ? { ...x, a } : x))),
    onError: (e, question) => setTurns((t) => t.map((x) => (x.q === question && !x.a ? { ...x, error: errorText(e) } : x))),
  });
  const send = (text: string) => {
    if (!text.trim() || ask.isPending) return;
    setTurns((t) => [...t, { q: text }]);
    ask.mutate(text);
    setQ("");
  };
  const submit = (e: FormEvent) => { e.preventDefault(); send(q); };
  return (
    <PageTransition>
      <PageHeader eyebrow="AI security assistant" title="Ask the patrol."
        lede="A LangChain tool-calling agent on local Qwen2.5 7B. It answers from tools over the index; the evidence each tool returned is shown under the answer. Without the LLM, a deterministic router answers from the same data." />
      <div className="mb-4 flex flex-wrap gap-2">
        {EXAMPLES.map((e) => (
          <button key={e} onClick={() => send(e)} className="border border-line px-3 py-1.5 text-left text-[13px] text-muted hover:border-brand hover:text-fg">{e}</button>
        ))}
      </div>
      <div className="space-y-5">
        {turns.map((t, k) => (
          <motion.div key={k} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="space-y-3">
            <div className="ml-auto max-w-2xl border border-line-strong bg-raised px-4 py-3 text-fg">{t.q}</div>
            <Card className="max-w-4xl">
              <CardBody>
                {!t.a && !t.error && <span className="font-mono text-xs uppercase text-brand animate-pulse">Analysing…</span>}
                {t.error && <span className="text-sev-critical">{t.error}</span>}
                {t.a && (
                  <>
                    <div className="mb-3 flex flex-wrap gap-2">
                      <Tag className={cn(t.a.mode === "llm" ? "border-ok text-ok" : "border-brand text-brand")}>
                        {t.a.mode === "llm" ? "LLM agent" : "offline router"}</Tag>
                      {t.a.tool_calls.map((c, j) => <Tag key={j}><Wrench className="mr-1 size-3" />{c.length > 70 ? `${c.slice(0, 70)}…` : c}</Tag>)}
                    </div>
                    <p className="whitespace-pre-wrap text-[15px] leading-relaxed">{t.a.answer}</p>
                    {(t.a.evidence ?? []).length > 0 && (
                      <details className="mt-4">
                        <summary className="cursor-pointer font-mono text-[11px] font-bold uppercase tracking-wider text-brand">
                          Retrieved evidence ({t.a.evidence?.length})
                        </summary>
                        {t.a.evidence?.map((ev, j) => (
                          <div key={j} className="mt-2 border border-line bg-canvas p-3">
                            <div className="font-mono text-[10px] uppercase text-muted">{String(ev.tool)} {JSON.stringify(ev.args)}</div>
                            <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap font-mono text-[11.5px] text-fg/90">{String(ev.output)}</pre>
                          </div>
                        ))}
                      </details>
                    )}
                  </>
                )}
              </CardBody>
            </Card>
          </motion.div>
        ))}
      </div>
      <form onSubmit={submit} className="sticky bottom-4 mt-8 flex gap-3">
        <input aria-label="question" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about the patrol…"
          className="h-12 flex-1 border border-fg bg-panel px-4 text-[15px] text-fg shadow-hard placeholder:text-muted focus:border-brand focus:outline-none" />
        <Button size="lg" type="submit" disabled={ask.isPending}><CornerDownLeft className="size-4" />Ask</Button>
      </form>
    </PageTransition>
  );
}
