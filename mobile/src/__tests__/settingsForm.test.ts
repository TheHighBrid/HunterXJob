import type { ServerSettings } from "@/api/types";
import { buildSettingsPatch, settingsToForm } from "@/settingsForm";

const settings: ServerSettings = {
  auth_mode: "api_key",
  application_mode: "dry_run",
  automation_enabled: false,
  live_submission: { locked: true, env_allow_live_submission: false, reason: "locked" },
  continuous_run_enabled: true,
  cycle_interval_minutes: 60,
  cycle_max_score: 50,
  cycle_max_prepare: 2,
  cycle_max_dry_runs: 3,
  max_dry_runs_per_day: 10,
  max_applications_per_day: 5,
  min_match_score: 60,
  min_salary_cad: 60000,
  quiet_hours_start: "23:00",
  quiet_hours_end: "07:00",
  timezone: "America/Toronto",
  target_locations: ["Ottawa", "Remote Canada"],
  target_keywords: ["fraud", "AML"],
  excluded_locations: [],
  excluded_titles: [],
  blacklisted_companies: [],
  sources: {
    greenhouse_boards: 2,
    lever_companies: 0,
    ashby_orgs: 1,
    workable_companies: 0,
    breezy_companies: 0,
    recruitee_companies: 0,
    workday_sites: 0,
    adzuna_countries: 0,
    smartrecruiters_companies: 0,
    generic_feeds: 0,
  },
  greenhouse_board_tokens: ["d2l", "geotab"],
  lever_companies: [],
  ashby_orgs: ["cohere"],
  workable_companies: [],
  breezy_companies: [],
  recruitee_companies: [],
  smartrecruiters_companies: [],
  workday_sites: [],
  llm_provider: "ollama",
  llm_fast_model: "llama3.2:1b",
  llm_quality_model: "llama3.2:3b",
  greenhouse_browser_verify: true,
  lever_browser_verify: false,
  ashby_browser_verify: false,
  backup_interval_hours: 24,
  backup_retention: 14,
  editable: [
    "automation_enabled", "max_applications_per_day", "max_dry_runs_per_day", "min_match_score", "min_salary_cad", "quiet_hours_start",
    "quiet_hours_end", "cycle_interval_minutes", "cycle_max_score", "cycle_max_prepare", "cycle_max_dry_runs",
    "target_locations", "target_keywords", "excluded_locations", "excluded_titles", "blacklisted_companies",
    "greenhouse_board_tokens", "lever_companies", "ashby_orgs",
  ],
  overridden: [],
};

describe("buildSettingsPatch", () => {
  it("is empty when nothing changed", () => {
    expect(buildSettingsPatch(settings, settingsToForm(settings))).toEqual({});
  });

  it("sends only changed, editable fields", () => {
    const form = { ...settingsToForm(settings), max_dry_runs_per_day: "4", target_keywords: "fraud, AML, KYC", automation_enabled: true };
    expect(buildSettingsPatch(settings, form)).toEqual({ max_dry_runs_per_day: 4, target_keywords: ["fraud", "AML", "KYC"], automation_enabled: true });
  });

  it("drops fields the server does not list as editable", () => {
    const locked = { ...settings, editable: ["min_match_score"] };
    const form = { ...settingsToForm(locked), automation_enabled: true, min_match_score: "70" };
    const patch = buildSettingsPatch(locked, form);
    expect(patch).toEqual({ min_match_score: 70 });
    expect(Object.keys(patch)).not.toContain("allow_live_submission");
  });

  it("sends edited source lists", () => {
    const form = { ...settingsToForm(settings), ashby_orgs: "cohere, wealthsimple", lever_companies: "pointclickcare" };
    expect(buildSettingsPatch(settings, form)).toEqual({ ashby_orgs: ["cohere", "wealthsimple"], lever_companies: ["pointclickcare"] });
  });

  it("sends edited min_salary_cad", () => {
    const form = { ...settingsToForm(settings), min_salary_cad: "75000" };
    expect(buildSettingsPatch(settings, form)).toEqual({ min_salary_cad: 75000 });
  });
});
