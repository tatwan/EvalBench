import { rmSync } from "node:fs";
import { tmpdir } from "node:os";

/** Removes the temporary database. Set EVALBENCH_KEEP=1 to look at what a failed test left. */
export default function cleanUp() {
  const dir = process.env.EVALBENCH_TEST_DIR;
  if (dir?.startsWith(tmpdir()) && !process.env.EVALBENCH_KEEP) rmSync(dir, { recursive: true, force: true });
}
