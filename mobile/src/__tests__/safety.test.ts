import { killSwitchRequest, REVIEW_ACTION_COPY, shouldSaveAnswerGlobally } from "@/safety";

describe("kill switch requests", () => {
  it("always allows engaging", () => {
    expect(killSwitchRequest(true, false)).toMatchObject({ engaged: true });
  });

  it("refuses to build a disengage request without confirmation", () => {
    expect(killSwitchRequest(false, false)).toBeNull();
    expect(killSwitchRequest(false, true)).toMatchObject({ engaged: false, confirm: true });
  });
});

describe("review action copy", () => {
  it("tells the owner that approving never submits", () => {
    expect(REVIEW_ACTION_COPY.approve.body).toMatch(/never submits/);
  });
});

describe("review vault preferences", () => {
  it("defaults to global while respecting an explicit job-only choice", () => {
    const preferences = new Map([["job-only", false], ["global", true]]);
    expect(shouldSaveAnswerGlobally(preferences, "missing")).toBe(true);
    expect(shouldSaveAnswerGlobally(preferences, "job-only")).toBe(false);
    expect(shouldSaveAnswerGlobally(preferences, "global")).toBe(true);
  });

  it("does not resolve inherited object properties as preferences", () => {
    const preferences = new Map<string, boolean>();
    expect(shouldSaveAnswerGlobally(preferences, "__proto__")).toBe(true);
    expect(shouldSaveAnswerGlobally(preferences, "constructor")).toBe(true);
    preferences.set("__proto__", false);
    expect(shouldSaveAnswerGlobally(preferences, "__proto__")).toBe(false);
  });
});
