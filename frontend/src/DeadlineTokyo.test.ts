// 27.23 in Asia/Tokyo. TZ is set before any date is made; the first test proves it took effect.
process.env.TZ = "Asia/Tokyo";

import { describe, expect, it } from "vitest";
import { deadlineText } from "./format";

describe("27.23 deadlineText in Tokyo", () => {
  it("really runs in the Tokyo time zone", () => {
    expect(new Date(2026, 11, 10, 12).getTimezoneOffset()).toBe(-540);
  });

  it("says Deadline today at 08:00 local on the deadline day (the UTC date is the day before)", () => {
    const now = new Date(2026, 11, 10, 8, 0);
    expect(now.getUTCDate()).toBe(9);
    expect(deadlineText("2026-12-10", now)).toBe("Deadline today");
  });

  it("says 1 day left at 08:00 local the day before the deadline", () => {
    expect(deadlineText("2026-12-10", new Date(2026, 11, 9, 8, 0))).toBe("1 day left");
  });

  it("says Deadline passed at 08:00 local the day after the deadline", () => {
    expect(deadlineText("2026-12-10", new Date(2026, 11, 11, 8, 0))).toBe("Deadline passed");
  });
});
