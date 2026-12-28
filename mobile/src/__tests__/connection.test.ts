import * as SecureStore from "expo-secure-store";
import { useConnection } from "@/store/connection";

describe("secure key hydration", () => {
  it("fails closed if the secure store rejects", async () => {
    jest.mocked(SecureStore.getItemAsync).mockRejectedValueOnce(new Error("secure store unavailable"));
    useConnection.setState({ apiKey: "stale", ready: false });
    await expect(useConnection.getState().hydrateKey()).resolves.toBeUndefined();
    expect(useConnection.getState()).toMatchObject({ apiKey: "", ready: true });
  });
});
