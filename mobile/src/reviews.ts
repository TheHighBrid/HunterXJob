/**
 * Pure helpers for review-task screens. describeRevalidateResult maps the
 * POST /api/review-tasks/revalidate body (RevalidateReviewResultOut) into
 * toast counts and copy. The server never sends top-level revalidated or
 * remaining_open; those names are only a boolean on each details[] item
 * and must not be read as counts.
 */
import type { RevalidateReviewResult } from "@/api/types";

export interface RevalidateResultView {
  examined: number;
  resolved: number;
  retained: number;
  promotedToReady: number;
  summary: string;
}

/** Format a revalidate response using examined, resolved, retained, and promoted_to_ready. */
export function describeRevalidateResult(result: RevalidateReviewResult): RevalidateResultView {
  const examined = result.examined;
  const resolved = result.resolved;
  const retained = result.retained;
  const promotedToReady = result.promoted_to_ready;
  const summary =
    resolved > 0
      ? `Auto-resolved ${resolved} task(s). Remaining open: ${retained}.`
      : `Checked ${examined} open task(s). Remaining open: ${retained}.`;
  const promotion = promotedToReady > 0 ? ` Promoted to ready: ${promotedToReady}.` : "";
  return {
    examined,
    resolved,
    retained,
    promotedToReady,
    summary: `${summary}${promotion}`,
  };
}
