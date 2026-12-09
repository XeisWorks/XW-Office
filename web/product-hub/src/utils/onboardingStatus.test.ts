import { describe, expect, it } from "vitest";
import { isChannelConfirmed } from "./onboardingStatus";

describe("onboarding status", () => {
  it("only presents confirmed channels as successful", () => {
    for (const state of ["created", "reused", "synced"]) expect(isChannelConfirmed(state)).toBe(true);
    for (const state of ["blocked", "error", "pending", "unknown"]) expect(isChannelConfirmed(state)).toBe(false);
  });
});
