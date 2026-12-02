/**
 * Pure helpers for the Answer Vault screen. describeSimulateResult maps the
 * server's /api/vault/simulate body (VaultSimulateResult) into UI copy.
 */
import type { VaultSimulateResult, VaultSimulateStatus } from "@/api/types";
import { humanize } from "@/utils/format";

export type SimulateResultTone = "success" | "warning";

export interface SimulateResultView {
  status: VaultSimulateStatus;
  tone: SimulateResultTone;
  statusLabel: string;
  answer: string;
  canonicalKey: string;
  source: string;
  confidenceLabel: string;
  explanation: string;
}

const STATUS_LABELS: Record<VaultSimulateStatus, string> = {
  resolved: "Resolved Automatically ✓",
  missing: "No Answer in Vault",
  review: "Escalates to Review",
};

/** Prefer a matched dropdown option when the server selected one; otherwise the stored vault value. */
function displayAnswer(result: VaultSimulateResult): string {
  if (result.status === "resolved") {
    return result.matched_option ?? result.stored_value ?? "—";
  }
  if (result.status === "review") {
    return result.stored_value ?? "—";
  }
  return "—";
}

/** UI fields for a vault simulate response. Reads status / stored_value / matched_option / canonical_key. */
export function describeSimulateResult(result: VaultSimulateResult): SimulateResultView {
  return {
    status: result.status,
    tone: result.status === "resolved" ? "success" : "warning",
    statusLabel: STATUS_LABELS[result.status],
    answer: displayAnswer(result),
    canonicalKey: humanize(result.canonical_key ?? result.resolved_key),
    source: humanize(result.source),
    confidenceLabel: `${Math.round(result.confidence * 100)}%`,
    explanation: result.explanation,
  };
}
