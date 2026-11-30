import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

/** Square, flat, 1px-bordered, uppercase mono (matches the reference's 12px / 600 / 0.08em buttons). */
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 border font-mono font-semibold uppercase tracking-[0.08em] " +
    "transition-colors duration-150 disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        primary: "border-brand-fill bg-brand-fill text-white hover:border-brand-fill-hover hover:bg-brand-fill-hover",
        secondary: "border-line-strong bg-transparent text-fg hover:border-fg hover:bg-raised",
        approve: "border-ok bg-ok text-ink hover:brightness-110",
        danger: "border-sev-critical bg-sev-critical text-ink hover:brightness-110",
        ghost: "border-transparent bg-transparent text-muted hover:border-line-strong hover:text-fg",
      },
      size: {
        sm: "h-8 px-3 text-[11px]",
        md: "h-11 px-5 text-[12px]",
        lg: "h-12 px-6 text-[12px]",
      },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {}

export function Button({ className, variant, size, ...props }: ButtonProps) {
  return <button className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}
