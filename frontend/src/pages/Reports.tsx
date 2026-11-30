import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api } from "@/api/client";
import { Markdown } from "@/components/Markdown";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { PageHeader } from "@/components/ui/typography";

export function Reports() {
  const rep = useQuery({ queryKey: ["report"], queryFn: api.report });
  const download = () => {
    const url = URL.createObjectURL(new Blob([rep.data ?? ""], { type: "text/markdown" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "security_report.md" });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <PageTransition>
      <PageHeader eyebrow="Reports" title="The day, on paper."
        lede="Daily, incident, vehicle, people and suspicious-activity summaries, built only from stored facts. Every line traces back to an alert, an incident or an entity."
        actions={<Button onClick={download} disabled={!rep.data}><Download className="size-4" />Markdown</Button>} />
      <Card tone="paper"><CardBody className="max-w-none">{rep.data ? <Markdown text={rep.data} /> : "Loading…"}</CardBody></Card>
    </PageTransition>
  );
}
