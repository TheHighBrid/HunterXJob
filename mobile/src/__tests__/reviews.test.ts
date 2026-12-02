/**
 * Revalidate result mapping. These assertions fail against the old
 * res.revalidated / res.remaining_open fallbacks on main 6ed1437.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { RevalidateReviewResult } from "@/api/types";
import { describeRevalidateResult } from "@/reviews";

const serverFixture = {
  examined: 4,
  resolved: 2,
  retained: 2,
  promoted_to_ready: 1,
  details: [{ task_id: "task-1", resolved: true, promoted_to_ready: true, revalidated: true }],
} satisfies RevalidateReviewResult;

const noneResolvedFixture = {
  examined: 3,
  resolved: 0,
  retained: 3,
  promoted_to_ready: 0,
  details: [{ task_id: "task-2", resolved: false, revalidated: true }],
} satisfies RevalidateReviewResult;

describe("describeRevalidateResult", () => {
  it("reads examined, resolved, retained, and promoted_to_ready from the real server shape", () => {
    const view = describeRevalidateResult(serverFixture);
    expect(view.examined).toBe(4);
    expect(view.resolved).toBe(2);
    expect(view.retained).toBe(2);
    expect(view.promotedToReady).toBe(1);
    expect(view.summary).toBe("Auto-resolved 2 task(s). Remaining open: 2. Promoted to ready: 1.");
    expect(view.summary).not.toMatch(/\bfilled\b/i);
    expect(view.summary).not.toMatch(/\btyped\b/i);

    const legacy = serverFixture as RevalidateReviewResult & {
      revalidated?: number;
      remaining_open?: number;
    };
    expect(legacy.revalidated).toBeUndefined();
    expect(legacy.remaining_open).toBeUndefined();
  });

  it("uses examined and retained when nothing was resolved", () => {
    const view = describeRevalidateResult(noneResolvedFixture);
    expect(view.resolved).toBe(0);
    expect(view.retained).toBe(3);
    expect(view.promotedToReady).toBe(0);
    expect(view.summary).toBe("Checked 3 open task(s). Remaining open: 3.");
  });
});

describe("revalidate screen wiring", () => {
  const appDir = join(__dirname, "../../app");
  const screens = [
    join(appDir, "(tabs)/index.tsx"),
    join(appDir, "(tabs)/review/index.tsx"),
    join(appDir, "(tabs)/review/[id].tsx"),
    join(appDir, "(tabs)/vault.tsx"),
  ];

  it("maps revalidate results through describeRevalidateResult and does not read legacy count fields", () => {
    for (const path of screens) {
      const src = readFileSync(path, "utf8");
      expect(src).toContain("describeRevalidateResult");
      expect(src).not.toMatch(/res\.revalidated/);
      expect(src).not.toMatch(/res\.remaining_open/);
    }
  });
});
