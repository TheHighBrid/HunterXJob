/**
 * Vault simulate UI mapping. These assertions fail against the old
 * simResult.resolved / simResult.value / simResult.category field mapping
 * and against useState<any> in vault.tsx on main 7674424.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { VaultSimulateResult } from "@/api/types";
import { describeSimulateResult } from "@/vault";

const resolvedFixture = {
  question: "Which work location would suit you?",
  canonical_key: "work_location",
  resolved_key: "work_location",
  status: "resolved",
  stored_value: "Remote Canada",
  source: "user",
  options_provided: 2,
  matched_option: "Remote - Canada",
  tier: "Tier 1: Exact Normalized Match",
  confidence: 1.0,
  explanation: "Matched 'Remote Canada' from key 'work_location' (source: user).",
} satisfies VaultSimulateResult;

const resolvedNoOptionsFixture = {
  question: "What time zone are you located in?",
  canonical_key: "time_zone",
  resolved_key: "time_zone",
  status: "resolved",
  stored_value: "Eastern Time (GMT-05:00)",
  source: "profile",
  options_provided: 0,
  matched_option: null,
  tier: null,
  confidence: 1.0,
  explanation: "Matched 'Eastern Time (GMT-05:00)' from key 'time_zone' (source: profile).",
} satisfies VaultSimulateResult;

const missingFixture = {
  question: "",
  canonical_key: null,
  status: "missing",
  stored_value: null,
  matched_option: null,
  tier: null,
  confidence: 0.0,
  explanation: "No question provided.",
} satisfies VaultSimulateResult;

const reviewFixture = {
  question: "Which work location would suit you?",
  canonical_key: "work_location",
  resolved_key: "work_location",
  status: "review",
  stored_value: "Remote Canada",
  source: "user",
  options_provided: 2,
  matched_option: null,
  tier: null,
  confidence: 0.0,
  explanation: "Resolved value 'Remote Canada' from key 'work_location', but none of the 2 options matched with high confidence (would route to human review).",
} satisfies VaultSimulateResult;

describe("describeSimulateResult", () => {
  it("shows a resolved match using matched_option and canonical_key, not value/category/resolved", () => {
    const view = describeSimulateResult(resolvedFixture);
    expect(view.status).toBe("resolved");
    expect(view.tone).toBe("success");
    expect(view.statusLabel).toBe("Resolved Automatically ✓");
    expect(view.answer).toBe("Remote - Canada");
    expect(view.canonicalKey).toBe("Work location");
    expect(view.source).toBe("User");
    expect(view.confidenceLabel).toBe("100%");
    expect(view.explanation).toContain("work_location");

    const legacy = resolvedFixture as VaultSimulateResult & {
      resolved?: boolean;
      value?: string;
      category?: string;
    };
    expect(legacy.resolved).toBeUndefined();
    expect(legacy.value).toBeUndefined();
    expect(legacy.category).toBeUndefined();
    expect(view.answer).not.toBe("—");
  });

  it("falls back to stored_value when no dropdown option was selected", () => {
    const view = describeSimulateResult(resolvedNoOptionsFixture);
    expect(view.status).toBe("resolved");
    expect(view.answer).toBe("Eastern Time (GMT-05:00)");
  });

  it("labels a missing vault answer and does not treat it as resolved", () => {
    const view = describeSimulateResult(missingFixture);
    expect(view.status).toBe("missing");
    expect(view.tone).toBe("warning");
    expect(view.statusLabel).toBe("No Answer in Vault");
    expect(view.answer).toBe("—");
    expect(view.canonicalKey).toBe("—");
    expect(view.source).toBe("—");
    expect(view.confidenceLabel).toBe("0%");
    expect(view.statusLabel).not.toBe("Resolved Automatically ✓");
  });

  it("labels an option-mismatch as review and still shows the stored vault value", () => {
    const view = describeSimulateResult(reviewFixture);
    expect(view.status).toBe("review");
    expect(view.tone).toBe("warning");
    expect(view.statusLabel).toBe("Escalates to Review");
    expect(view.answer).toBe("Remote Canada");
    expect(view.confidenceLabel).toBe("0%");
  });

  it("does not describe the result as filled or typed", () => {
    const views = [resolvedFixture, resolvedNoOptionsFixture, missingFixture, reviewFixture].map(describeSimulateResult);
    for (const view of views) {
      const visible = [view.statusLabel, view.answer, view.canonicalKey, view.source, view.confidenceLabel, view.explanation].join("\n");
      expect(visible).not.toMatch(/\bfilled\b/i);
      expect(visible).not.toMatch(/\btyped\b/i);
    }
  });
});

describe("vault screen wiring", () => {
  const vaultSrc = readFileSync(join(__dirname, "../../app/(tabs)/vault.tsx"), "utf8");

  it("types simResult as VaultSimulateResult and maps it through describeSimulateResult", () => {
    expect(vaultSrc).toContain("VaultSimulateResult");
    expect(vaultSrc).toContain("describeSimulateResult");
    expect(vaultSrc).toMatch(/useState<VaultSimulateResult \| null>/);
    expect(vaultSrc).not.toMatch(/useState<any/);
    expect(vaultSrc).not.toMatch(/simResult\.resolved/);
    expect(vaultSrc).not.toMatch(/simResult\.value/);
    expect(vaultSrc).not.toMatch(/simResult\.category/);
  });
});
