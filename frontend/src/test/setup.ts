import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// unmount between tests (RTL only does this automatically when vitest globals are enabled)
afterEach(() => cleanup());
