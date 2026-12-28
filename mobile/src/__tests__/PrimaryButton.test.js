import { PrimaryButton } from "@/components/PrimaryButton";

jest.mock("@/theme", () => ({ useTheme: () => ({ primary: "#123456" }) }));

describe("PrimaryButton interaction lock", () => {
  test.each([
    [undefined, undefined, false],
    [false, true, true],
    [true, false, true],
    [true, true, true],
    [undefined, true, true],
    [false, false, false],
  ])("disabled=%s loading=%s gives disabled=%s", (disabled, loading, expected) => {
    const button = PrimaryButton({ title: "Save", onPress: jest.fn(), disabled, loading });
    expect(button.props.disabled).toBe(expected);
  });
});
