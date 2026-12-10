// 27.23 in America/Los_Angeles. TZ is set before any date is made; the first test proves it took effect.
process.env.TZ = "America/Los_Angeles";

import { describe, expect, it } from "vitest";
import { deadlineText } from "./format";

describe("27.23 deadlineText in Los Angeles", () => {
  it("really runs in the Los Angeles time zone", () => {
    expect(new Date(2026, 11, 10, 12).getTimezoneOffset()).toBe(480);
  });

  it("says 1 day left at 20:00 local the day before the deadline (the UTC date is already the deadline day)", () => {
    const now = new Date(2026, 11, 9, 20, 0);
    expect(now.getUTCDate()).toBe(10);
    expect(deadlineText("2026-12-10", now)).toBe("1 day left");
  });

  it("says Deadline today at 20:00 local on the deadline day", () => {
    expect(deadlineText("2026-12-10", new Date(2026, 11, 10, 20, 0))).toBe("Deadline today");
  });

  it("says Deadline passed at 20:00 local only after local midnight", () => {
    expect(deadlineText("2026-12-10", new Date(2026, 11, 10, 23, 59))).toBe("Deadline today");
    expect(deadlineText("2026-12-10", new Date(2026, 11, 11, 0, 1))).toBe("Deadline passed");
  });
});
