import test from "node:test";
import assert from "node:assert/strict";

import { parseCoordinateInput } from "./coordinates.ts";

test("blank coordinate fields are treated as no custom coordinate", () => {
  const parsed = parseCoordinateInput("", "");

  assert.equal(parsed.hasCoordinate, false);
  assert.equal(parsed.error, null);
  assert.deepEqual(parsed.query, {});
  assert.equal(parsed.key, "no-coordinate");
});

test("latitude and longitude are required together", () => {
  const parsed = parseCoordinateInput("52.52", "");

  assert.equal(parsed.hasCoordinate, false);
  assert.match(parsed.error ?? "", /together/);
});

test("valid Germany coordinate produces API query values and a stable cache key", () => {
  const parsed = parseCoordinateInput("52.52", "13.405");

  assert.equal(parsed.hasCoordinate, true);
  assert.equal(parsed.error, null);
  assert.deepEqual(parsed.query, { latitude: 52.52, longitude: 13.405 });
  assert.equal(parsed.key, "52.5200:13.4050");
});

test("coordinates outside the Germany range are rejected", () => {
  const parsed = parseCoordinateInput("48.0", "16.0");

  assert.equal(parsed.hasCoordinate, false);
  assert.match(parsed.error ?? "", /Germany range/);
});
