import test from "node:test";
import assert from "node:assert/strict";

import {
  formatDisplayDateTime,
  formatDisplayTime,
  resolveTimeWindowAt,
} from "./time.ts";

test("formatDisplayDateTime shows Budapest local time first and UTC second", () => {
  const value = formatDisplayDateTime("2026-04-07T09:39:00Z");

  assert.match(value, /07 Apr 2026, 11:39 Budapest/);
  assert.match(value, /\(09:39 UTC\)$/);
});

test("formatDisplayTime keeps UTC visible beside the local dashboard hour", () => {
  const value = formatDisplayTime("2026-04-07T09:39:00Z");

  assert.match(value, /^11:39 Budapest \(09:39 UTC\)$/);
});

test("resolveTimeWindowAt keeps today in UTC even when display is local-first", () => {
  const window = resolveTimeWindowAt("today", undefined, undefined, new Date("2026-04-07T09:39:00Z"));

  assert.deepEqual(window, {
    latest: false,
    date_from: "2026-04-07T00:00:00.000Z",
    date_to: "2026-04-07T09:39:00.000Z",
  });
});

test("resolveTimeWindowAt keeps previous day on UTC calendar boundaries", () => {
  const window = resolveTimeWindowAt("previous_day", undefined, undefined, new Date("2026-04-07T09:39:00Z"));

  assert.deepEqual(window, {
    latest: false,
    date_from: "2026-04-06T00:00:00.000Z",
    date_to: "2026-04-06T23:59:59.000Z",
  });
});
