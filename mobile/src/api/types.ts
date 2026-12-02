/**
 * Friendly names for the generated v2 API types in src/api/schema.d.ts
 * (from v2/openapi.json via `npm run api:generate`; `npm run api:check` in CI).
 * Do not hand-edit the aliases below.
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
 * RevalidateReviewResultOut schema (`details` included). The server does
 * not send top-level revalidated or remaining_open fields.
 */
export type RevalidateReviewResult = Schemas["RevalidateReviewResultOut"];

/** POST /api/answers — AnswerSavedOut */
export type SaveAnswerResult = Schemas["AnswerSavedOut"];

/** GET /api/answers — AnswerOut */
export type AnswerListItem = Schemas["AnswerOut"];
export type AnswerList = AnswerListItem[];

/** DELETE /api/answers/{answer_id} — AnswerDeletedOut */
export type DeleteAnswerResult = Schemas["AnswerDeletedOut"];

/** One QUESTION_CATALOG entry in GET /api/vault/catalog */
export type VaultCatalogItem = Schemas["VaultCatalogItemOut"];

/** Server's verified-profile candidate block in GET /api/vault/catalog; empty when no verified facts. */
export type VaultCatalogCandidate = Schemas["VaultCandidateOut"];

/** GET /api/vault/catalog — VaultCatalogOut */
export type VaultCatalog = Schemas["VaultCatalogOut"];

/** POST /api/vault/simulate — VaultSimulateOut */
export type VaultSimulateResult = Schemas["VaultSimulateOut"];
export type VaultSimulateStatus = VaultSimulateResult["status"];

/** POST /api/jobs/{job_id}/run-autonomous — AutonomousJobRunOut */
export type RunJobAutonomousResult = Schemas["AutonomousJobRunOut"];

/** POST /api/autonomous/run — AutonomousRunOut. `errors` is a count. */
export type AutonomousRunResult = Schemas["AutonomousRunOut"];

/** POST /api/applications/{application_id}/approve — ApplicationApprovedOut */
export type ApproveApplicationResult = Schemas["ApplicationApprovedOut"];

/** form.summary on some execute_apply outcomes. Extra keys are allowed. */
export type ApplyFormSummary = Schemas["ApplyFormSummaryOut"];

/** One approved material in the dry-run manifest. */
export type ApplyMaterialEntry = Schemas["ApplyMaterialEntryOut"];

/** material_store.manifest: approved attachments plus skip reasons. */
export type ApplyMaterialsManifest = Schemas["ApplyMaterialsManifestOut"];

/** POST /api/applications/{application_id}/apply — ApplyResultOut */
export type ExecuteApplyResult = Schemas["ApplyResultOut"];

/** One file in GET /api/jobs/{job_id}/artifacts */
export type JobArtifact = Schemas["ArtifactOut"];

/** GET /api/jobs/{job_id}/artifacts — JobArtifactsOut */
export type JobArtifacts = Schemas["JobArtifactsOut"];
