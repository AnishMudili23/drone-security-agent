import { motion } from "framer-motion";
import type { ReactNode } from "react";

/** Purposeful motion only: pages rise in once; list items stagger so new items are noticed. */
export function PageTransition({ children }: { children: ReactNode }) {
  return (
    <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, ease: [0.2, 0.9, 0.1, 1] }}>
      {children}
    </motion.div>
  );
}

export function Rise({ children, i = 0 }: { children: ReactNode; i?: number }) {
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
      transition={{ delay: Math.min(i, 12) * 0.035, duration: 0.2 }}>
      {children}
    </motion.div>
  );
}
