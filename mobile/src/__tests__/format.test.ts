import { humanize } from "@/utils/format";

describe("stage labels", () => {
  it("retains known labels and normalizes unknown values", () => {
    expect(humanize("ready_to_apply")).toBe("Ready to Apply");
    expect(humanize("new_stage")).toBe("New stage");
  });

  it("treats prototype names as ordinary strings", () => {
    expect(humanize("constructor")).toBe("Constructor");
    expect(typeof humanize("__proto__")).toBe("string");
    expect(humanize("toString")).toBe("ToString");
  });
});
