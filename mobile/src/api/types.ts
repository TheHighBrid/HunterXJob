/**
 * Friendly names for the generated v2 API types, plus a few hand-written
 * response interfaces for endpoints that still have no server response_model.
 *
 * Do not hand-edit the generated aliases below: they come from
 * src/api/schema.d.ts, which is generated from v2/openapi.json
 * (`npm run api:generate`; `npm run api:check` in CI).
 */
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type Paths = paths;
export type AuthCheck = Schemas["AuthCheckOut"];
export type Health = Schemas["HealthOut"];
export type ServerSettings = Schemas["SettingsOut"];
export type SettingsPatch = Schemas["SettingsPatch"];
export type Summary = Schemas["SummaryOut"];
export type HistoryDay = Schemas["HistoryDayOut"];
export type Job = Schemas["JobOut"];
export type JobDetail = Schemas["JobDetailOut"];
export type FormStatus = Schemas["FormStatusOut"];
export type FormPreview = Schemas["FormPreviewOut"];
export type BlockedField = Schemas["BlockedFieldOut"];
export type ReviewTask = Schemas["ReviewTaskOut"];
export type ReviewTaskDetail = Schemas["ReviewTaskDetailOut"];
export type ReviewAction = Schemas["ReviewActionOut"];
export type ReviewResolution = Schemas["ReviewResolveIn"]["resolution"];
export type SchedulerStatus = Schemas["SchedulerStatusOut"];
export type Cycle = Schemas["CycleOut"];
export type RunCycle = Schemas["RunCycleOut"];
export type KillSwitch = Schemas["KillSwitchOut"];
export type KillSwitchRequest = Schemas["KillSwitchIn"];
export type Backups = Schemas["BackupsOut"];
export type Backup = Schemas["BackupOut"];
export type Material = Schemas["MaterialOut"];
export type MaterialDetail = Schemas["MaterialDetailOut"];
export type JobMaterials = Schemas["JobMaterialsOut"];
export type MaterialAction = Schemas["MaterialActionOut"];
export type ProfileFact = Schemas["ProfileFactOut"];
export type Profile = Schemas["ProfileOut"];
export type ProfileImport = Schemas["ProfileImportIn"];
export type ProfileImportResult = Schemas["ProfileImportOut"];
export type FactCategory = Schemas["FactCreateIn"]["category"];
export type FactRemoved = Schemas["FactRemovedOut"];

/**
 * POST /api/review-tasks/revalidate. The 200 body is the generated
 * RevalidateReviewResultOut schema (`details` included). Optional
 * `revalidated` and `remaining_open` are legacy fields still read by
 * current app callers; they are not on the generated schema.
 */
export type RevalidateReviewResult = Schemas["RevalidateReviewResultOut"] & {
  revalidated?: number;
  remaining_open?: number;
};

/**
 * Hand-written response shapes for routes whose FastAPI handlers return
 * `dict[str, object]` / `list[dict[str, object]]` with no response_model.
 * Keys were checked against the return dicts in v2/app/main.py (and, for
 * execute_apply, v2/app/pipeline.py). Do not replace these with the
 * generated `{ [key: string]: unknown }` path types.
 */

/** POST /api/answers — v2/app/main.py save_answer */
export interface SaveAnswerResult {
  id: string;
  key: string;
  scope: string;
  source: string;
}

/** GET /api/answers — v2/app/main.py list_answers */
export interface AnswerListItem {
  id: string;
  key: string;
  value: string;
  source: string;
  scope: string;
  confidence: number;
  sensitive: boolean;
  note: string;
  created_at: string | null;
  updated_at: string | null;
}

export type AnswerList = AnswerListItem[];

/** DELETE /api/answers/{answer_id} — v2/app/main.py delete_answer */
export interface DeleteAnswerResult {
  deleted: boolean;
  id: string;
  key: string;
}

/** One QUESTION_CATALOG entry in GET /api/vault/catalog */
export interface VaultCatalogItem {
  id: string | null;
  canonical_key: string | null;
  label: string;
  category: string;
  setup_group: string;
  resolved_answer: string;
  description: string;
}

/** Hard-coded candidate block in GET /api/vault/catalog */
export interface VaultCatalogCandidate {
  name: string;
  location: string;
  languages: string[];
  work_authorization: string;
}

/** GET /api/vault/catalog — v2/app/main.py get_vault_catalog */
export interface VaultCatalog {
  catalog_size: number;
  items: VaultCatalogItem[];
  candidate: VaultCatalogCandidate;
}

/**
 * POST /api/vault/simulate — v2/app/main.py simulate_vault_matching.
 * The empty-question path omits resolved_key, source, and options_provided.
 */
export type VaultSimulateStatus = "resolved" | "missing" | "review";

export interface VaultSimulateResult {
  question: string;
  canonical_key: string | null;
  status: VaultSimulateStatus;
  stored_value: string | null;
  matched_option: string | null;
  tier: string | null;
  confidence: number;
  explanation: string;
  resolved_key?: string;
  source?: string | null;
  options_provided?: number;
}

/**
 * POST /api/jobs/{job_id}/run-autonomous — v2/app/main.py run_job_autonomous
 * (AutonomousApplicationRecord). evidence_sha256 and error are optional on
 * the record and may be null.
 */
export interface RunJobAutonomousResult {
  job_id: string;
  status: string;
  submitted: boolean;
  platform: string;
  stage: string;
  evidence_sha256: string | null;
  error: string | null;
}

/**
 * POST /api/autonomous/run — v2/app/main.py trigger_autonomous_run
 * (AutonomousRunSummary). `errors` is a count, not a string list.
 * `finished_at` may be null if the run aborts early.
 */
export interface AutonomousRunResult {
  started_at: string;
  finished_at: string | null;
  aborted_by_kill_switch: boolean;
  candidates_considered: number;
  shortlisted: number;
  submitted_live: number;
  verified_dry_runs: number;
  skipped_duplicates: number;
  errors: number;
}

/** POST /api/applications/{application_id}/approve — v2/app/main.py approve */
export interface ApproveApplicationResult {
  id: string;
  stage: string;
  job_stage: string;
}

/** Form snapshot attached to some execute_apply outcomes (form.summary). */
export interface ApplyFormSummary {
  source: string;
  url?: string;
  fields_total?: number;
  warnings?: string[];
}

/** One approved material in the dry-run manifest (material_store.manifest_entry). */
export interface ApplyMaterialEntry {
  material_id: string;
  kind: string;
  version: number;
  status: string;
  content_sha256: string;
  pdf_sha256?: string | null;
  docx_sha256?: string | null;
  profile_sha256?: string | null;
}

/** material_store.manifest: approved attachments plus skip reasons. */
export interface ApplyMaterialsManifest {
  attached: ApplyMaterialEntry[];
  problems: string[];
}

/**
 * POST /api/applications/{application_id}/apply — execute_apply in
 * v2/app/pipeline.py (and the liveness / form-unavailable / review helpers).
 * Every path includes status, application_id, and submitted. Other keys
 * depend on the outcome (dry_run_complete, needs_review, deferred, closed).
 */
export interface ExecuteApplyResult {
  status: string;
  application_id: string;
  submitted: boolean;
  reason?: string;
  detail?: string;
  form_source?: string | null;
  form?: ApplyFormSummary;
  adapter?: string;
  maturity?: string;
  filled?: string[];
  materials?: ApplyMaterialsManifest;
  blockers?: string[];
  blocked_fields?: string[];
}

/** One file in GET /api/jobs/{job_id}/artifacts */
export interface JobArtifact {
  name: string;
  size_bytes: number;
  url: string;
}

/** GET /api/jobs/{job_id}/artifacts — v2/app/main.py list_job_artifacts */
export interface JobArtifacts {
  job_id: string;
  artifacts: JobArtifact[];
}
