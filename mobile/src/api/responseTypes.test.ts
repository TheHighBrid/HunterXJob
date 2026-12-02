/**
 * Type-level and fixture checks for the hand-written (and revalidate)
 * response interfaces. Fixtures mirror the return dicts in v2/app/main.py
 * and, for apply, v2/app/pipeline.py.
 */
import type {
  AnswerListItem,
  ApproveApplicationResult,
  AutonomousRunResult,
  DeleteAnswerResult,
  ExecuteApplyResult,
  JobArtifacts,
  RevalidateReviewResult,
  RunJobAutonomousResult,
  SaveAnswerResult,
  VaultCatalog,
  VaultSimulateResult,
} from "./types";

const revalidateFixture = {
  examined: 4,
  resolved: 2,
  retained: 2,
  promoted_to_ready: 1,
  details: [{ task_id: "task-1", outcome: "resolved" }],
  revalidated: 2,
  remaining_open: 2,
} satisfies RevalidateReviewResult;

// @ts-expect-error examined is required on RevalidateReviewResultOut
const _missingExamined: RevalidateReviewResult = {
  resolved: 0,
  retained: 0,
  promoted_to_ready: 0,
  details: [],
};

const saveAnswerFixture = {
  id: "ans-1",
  key: "work_location",
  scope: "global",
  source: "user",
} satisfies SaveAnswerResult;

const answerListItemFixture = {
  id: "ans-1",
  key: "work_location",
  value: "Remote Canada",
  source: "user",
  scope: "global",
  confidence: 1.0,
  sensitive: false,
  note: "Added from mobile Answer Vault",
  created_at: "2026-12-02T18:00:00+00:00",
  updated_at: null,
} satisfies AnswerListItem;

const deleteAnswerFixture = {
  deleted: true,
  id: "ans-1",
  key: "work_location",
} satisfies DeleteAnswerResult;

const vaultCatalogFixture = {
  catalog_size: 1,
  items: [
    {
      id: "work_location",
      canonical_key: "work_location",
      label: "Work location",
      category: "location",
      setup_group: "Preferences",
      resolved_answer: "Ottawa / Remote Canada",
      description: "Preferred work location",
    },
  ],
  candidate: {
    name: "Mohamed Alem",
    location: "Ottawa, ON, Canada",
    languages: ["English (Fluent)", "French (Bilingual)"],
    work_authorization: "Canadian Citizen / Authorized without sponsorship",
  },
} satisfies VaultCatalog;

const simulateEmptyFixture = {
  question: "",
  canonical_key: null,
  status: "missing",
  stored_value: null,
  matched_option: null,
  tier: null,
  confidence: 0.0,
  explanation: "No question provided.",
} satisfies VaultSimulateResult;

const simulateResolvedFixture = {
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

const runJobAutonomousFixture = {
  job_id: "job-1",
  status: "dry_run_verified",
  submitted: false,
  platform: "greenhouse",
  stage: "ready_to_apply",
  evidence_sha256: "abc123",
  error: null,
} satisfies RunJobAutonomousResult;

const autonomousRunFixture = {
  started_at: "2026-12-02T18:00:00+00:00",
  finished_at: "2026-12-02T18:01:00+00:00",
  aborted_by_kill_switch: false,
  candidates_considered: 10,
  shortlisted: 4,
  submitted_live: 0,
  verified_dry_runs: 3,
  skipped_duplicates: 1,
  errors: 0,
} satisfies AutonomousRunResult;

const approveApplicationFixture = {
  id: "app-1",
  stage: "approved",
  job_stage: "ready_to_apply",
} satisfies ApproveApplicationResult;

const executeApplyCompleteFixture = {
  status: "dry_run_complete",
  application_id: "app-1",
  adapter: "greenhouse",
  maturity: "certified",
  form_source: "live_form",
  form: { source: "live_form", url: "https://example.com/apply", fields_total: 8, warnings: [] },
  filled: ["first_name", "work_location"],
  materials: { attached: [], problems: [] },
  submitted: false,
} satisfies ExecuteApplyResult;

const executeApplyReviewFixture = {
  status: "needs_review",
  reason: "ambiguous_question",
  blockers: ["ambiguous_question"],
  blocked_fields: ["salary_expectation"],
  application_id: "app-1",
  form: { source: "live_form" },
  submitted: false,
} satisfies ExecuteApplyResult;

const executeApplyDeferredFixture = {
  status: "deferred",
  reason: "liveness_unknown",
  detail: "Posting liveness is not yet confirmed.",
  application_id: "app-1",
  form_source: null,
  submitted: false,
} satisfies ExecuteApplyResult;

const jobArtifactsFixture = {
  job_id: "job-1",
  artifacts: [{ name: "pre_submit.png", size_bytes: 2048, url: "/api/jobs/job-1/artifacts/pre_submit.png" }],
} satisfies JobArtifacts;

function expectKeys(obj: object, keys: string[]) {
  for (const key of keys) {
    expect(obj).toHaveProperty(key);
  }
}

void _missingExamined;

describe("typed API response fixtures", () => {
  it("revalidateReviews matches RevalidateReviewResultOut plus optional legacy fields", () => {
    expectKeys(revalidateFixture, [
      "examined",
      "resolved",
      "retained",
      "promoted_to_ready",
      "details",
      "revalidated",
      "remaining_open",
    ]);
    expect(Array.isArray(revalidateFixture.details)).toBe(true);
    expect(revalidateFixture.examined).toBe(4);
  });

  it("saveAnswer matches main.py save_answer", () => {
    expectKeys(saveAnswerFixture, ["id", "key", "scope", "source"]);
  });

  it("listAnswers items include confidence, sensitive, and timestamps", () => {
    expectKeys(answerListItemFixture, [
      "id",
      "key",
      "value",
      "source",
      "scope",
      "confidence",
      "sensitive",
      "note",
      "created_at",
      "updated_at",
    ]);
    expect(answerListItemFixture.updated_at).toBeNull();
  });

  it("deleteAnswer matches main.py delete_answer", () => {
    expectKeys(deleteAnswerFixture, ["deleted", "id", "key"]);
    expect(deleteAnswerFixture.deleted).toBe(true);
  });

  it("vaultCatalog matches main.py get_vault_catalog", () => {
    expectKeys(vaultCatalogFixture, ["catalog_size", "items", "candidate"]);
    expectKeys(vaultCatalogFixture.items[0], [
      "id",
      "canonical_key",
      "label",
      "category",
      "setup_group",
      "resolved_answer",
      "description",
    ]);
    expectKeys(vaultCatalogFixture.candidate, ["name", "location", "languages", "work_authorization"]);
    expect(vaultCatalogFixture.catalog_size).toBe(1);
  });

  it("simulateVault empty-question body uses status missing and null values", () => {
    expectKeys(simulateEmptyFixture, [
      "question",
      "canonical_key",
      "status",
      "stored_value",
      "matched_option",
      "tier",
      "confidence",
      "explanation",
    ]);
    expect(simulateEmptyFixture.status).toBe("missing");
  });

  it("simulateVault resolved body includes canonical_key, stored_value, and matched_option", () => {
    expectKeys(simulateResolvedFixture, [
      "question",
      "canonical_key",
      "resolved_key",
      "status",
      "stored_value",
      "source",
      "options_provided",
      "matched_option",
      "tier",
      "confidence",
      "explanation",
    ]);
    expect(simulateResolvedFixture.status).toBe("resolved");
  });

  it("runJobAutonomous matches main.py run_job_autonomous", () => {
    expectKeys(runJobAutonomousFixture, [
      "job_id",
      "status",
      "submitted",
      "platform",
      "stage",
      "evidence_sha256",
      "error",
    ]);
    expect(runJobAutonomousFixture.submitted).toBe(false);
    expect(runJobAutonomousFixture.error).toBeNull();
  });

  it("runAutonomousBatch matches main.py trigger_autonomous_run (errors is a count)", () => {
    expectKeys(autonomousRunFixture, [
      "started_at",
      "finished_at",
      "aborted_by_kill_switch",
      "candidates_considered",
      "shortlisted",
      "submitted_live",
      "verified_dry_runs",
      "skipped_duplicates",
      "errors",
    ]);
    expect(typeof autonomousRunFixture.errors).toBe("number");
  });

  it("approveApplication matches main.py approve", () => {
    expectKeys(approveApplicationFixture, ["id", "stage", "job_stage"]);
  });

  it("executeApply dry-run, review, and deferred bodies match pipeline.execute_apply", () => {
    expectKeys(executeApplyCompleteFixture, [
      "status",
      "application_id",
      "adapter",
      "maturity",
      "form_source",
      "form",
      "filled",
      "materials",
      "submitted",
    ]);
    expect(executeApplyCompleteFixture.status).toBe("dry_run_complete");
    expect(executeApplyCompleteFixture.submitted).toBe(false);

    expectKeys(executeApplyReviewFixture, [
      "status",
      "reason",
      "blockers",
      "blocked_fields",
      "application_id",
      "form",
      "submitted",
    ]);
    expect(executeApplyReviewFixture.status).toBe("needs_review");

    expectKeys(executeApplyDeferredFixture, [
      "status",
      "reason",
      "detail",
      "application_id",
      "form_source",
      "submitted",
    ]);
    expect(executeApplyDeferredFixture.form_source).toBeNull();
  });

  it("jobArtifacts matches main.py list_job_artifacts", () => {
    expectKeys(jobArtifactsFixture, ["job_id", "artifacts"]);
    expectKeys(jobArtifactsFixture.artifacts[0], ["name", "size_bytes", "url"]);
  });
});
