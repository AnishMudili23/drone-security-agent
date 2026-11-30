import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/cn";

/** Panels: square, 1px hairline, flat. "light" is the emphasised panel (orange hairline); "paper" is the light
 * document surface (reports, summaries) from the reference's light section bands. */
const cardVariants = cva("relative border", {
  variants: {
    tone: {
      dark: "border-line bg-panel",
      light: "border-brand/40 bg-panel",
      flat: "border-line bg-transparent",
      alert: "border-sev-critical/70 bg-panel",
      paper: "border-paper-line bg-paper text-paper-body [&_b]:text-paper-fg",
    },
  },
  defaultVariants: { tone: "dark" },
});

export interface CardProps extends HTMLAttributes<HTMLDivElement>, VariantProps<typeof cardVariants> {}

export function Card({ className, tone, ...props }: CardProps) {
  return <div className={cn(cardVariants({ tone }), className)} {...props} />;
}

/** Card header: index number + uppercase mono label (e.g. "01 / PERCEPTION"), optional right slot. */
export function CardHeader({ index, title, right, className }: {
  index?: string; title: ReactNode; right?: ReactNode; className?: string;
}) {
  return (
    <div className={cn("flex items-center justify-between gap-3 border-b border-dotted border-line-strong px-4 py-2.5", className)}>
      <div className="flex items-center gap-2 font-mono text-[11px] font-medium uppercase tracking-[0.12em] text-fg">
        {index && <><span className="text-brand">{index}</span><span className="text-muted" aria-hidden>/</span></>}
        <span>{title}</span>
      </div>
      {right}
    </div>
  );
}

export function CardBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("p-4", className)} {...props} />;
}
