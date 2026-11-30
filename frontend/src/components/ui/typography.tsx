import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** Editorial headline in the serif display face (Lora, regular weight, tight tracking), sentence case.
 * Wrap one word in <em> for the italic orange accent. Ends with a full stop, by convention.
 * "hero" is the oversized landing size; "page" is the compact size for working screens. */
export function Display({ children, className, size = "hero" }: {
  children: ReactNode; className?: string; size?: "hero" | "page";
}) {
  return (
    <h1 className={cn("font-display font-normal tracking-[-0.02em] text-fg [&_em]:italic [&_em]:text-brand",
      size === "hero" ? "text-[34px] leading-[1.08] sm:text-[44px] lg:text-[54px]"
        : "text-[26px] leading-[1.15] sm:text-[30px] lg:text-[34px]", className)}>
      {children}
    </h1>
  );
}

/** Small uppercase mono label with a square bullet, above a headline or value. */
export function Eyebrow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center gap-2 font-mono text-[12px] font-normal uppercase tracking-[0.12em] text-brand",
      className)}>
      <span className="size-1.5 shrink-0 bg-brand" aria-hidden />
      {children}
    </div>
  );
}

export function SectionTitle({ children, className }: { children: ReactNode; className?: string }) {
  return <h2 className={cn("font-display text-[22px] font-normal leading-snug tracking-[-0.02em] text-fg", className)}>{children}</h2>;
}

/** Page header: eyebrow, display headline, one-line lede, optional actions on the right. */
export function PageHeader({ eyebrow, title, lede, actions, size = "page" }: {
  eyebrow: string; title: ReactNode; lede?: ReactNode; actions?: ReactNode; size?: "hero" | "page";
}) {
  return (
    <header className={cn("flex flex-col gap-5 border-b border-dotted border-line-strong lg:flex-row lg:items-end lg:justify-between",
      size === "hero" ? "mb-8 pb-6" : "mb-6 pb-5")}>
      <div className="max-w-3xl">
        <Eyebrow>{eyebrow}</Eyebrow>
        <Display className={size === "hero" ? "mt-3" : "mt-2"} size={size}>{title}</Display>
        {lede && <p className={cn("max-w-2xl leading-relaxed text-fg-2", size === "hero" ? "mt-4 text-[17px]" : "mt-2 text-[15px]")}>{lede}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-3">{actions}</div>}
    </header>
  );
}
