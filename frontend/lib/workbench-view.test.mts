import test from "node:test";
import assert from "node:assert/strict";

import {
  buildSarahSiteDeltaStat,
  findWorkbenchAgreementStat,
  matchesWorkbenchCompareSelection,
  matchesWorkbenchRawSelection,
  predictedWorkbenchLegend,
} from "./workbench-view.ts";

test("raw workbench data is only current when the scope matches", () => {
  assert.equal(matchesWorkbenchRawSelection({ scope: "germany" }, "globe"), false);
  assert.equal(matchesWorkbenchRawSelection({ scope: "globe" }, "globe"), true);
});

test("raw workbench data is only current when the coordinate matches", () => {
  assert.equal(
    matchesWorkbenchRawSelection(
      { scope: "germany", selected_coordinate: { latitude: 52.52, longitude: 13.405, label: "52.5200N, 13.4050E" } },
      "germany",
      "52.5200:13.4050",
    ),
    true,
  );
  assert.equal(
    matchesWorkbenchRawSelection(
      { scope: "germany", selected_coordinate: { latitude: 52.52, longitude: 13.405, label: "52.5200N, 13.4050E" } },
      "germany",
      "50.0000:10.0000",
    ),
    false,
  );
});

test("compare workbench data is ignored when it belongs to the previous Germany selection", () => {
  assert.equal(
    matchesWorkbenchCompareSelection(
      {
        anchor_scope: "germany",
        anchor_timestamp_utc: "2026-04-17T09:27:00Z",
        anchor_frame: { product_id: "MSG-RSS-anchor" },
      },
      {
        scope: "globe",
        anchorTimestamp: "2026-04-17T09:27:00Z",
        anchorProductId: "MSG-HRSEVIRI-anchor",
      },
    ),
    false,
  );
});

test("compare workbench data stays valid for same-scope refreshes", () => {
  assert.equal(
    matchesWorkbenchCompareSelection(
      {
        anchor_scope: "globe",
        anchor_timestamp_utc: "2026-04-17T09:27:00Z",
        anchor_frame: { product_id: "MSG-HRSEVIRI-anchor" },
      },
      {
        scope: "globe",
        anchorTimestamp: "2026-04-17T09:27:00Z",
        anchorProductId: "MSG-HRSEVIRI-anchor",
      },
    ),
    true,
  );
});

test("compare workbench data is ignored when the coordinate belongs to an older selection", () => {
  assert.equal(
    matchesWorkbenchCompareSelection(
      {
        anchor_scope: "germany",
        anchor_timestamp_utc: "2026-04-17T09:27:00Z",
        anchor_frame: { product_id: "MSG-RSS-anchor" },
        selected_coordinate: { latitude: 52.52, longitude: 13.405, label: "52.5200N, 13.4050E" },
      },
      {
        scope: "germany",
        anchorTimestamp: "2026-04-17T09:27:00Z",
        anchorProductId: "MSG-RSS-anchor",
        coordinateKey: "50.0000:10.0000",
      },
    ),
    false,
  );
});

test("generated workbench legend prefers the predicted legend payload", () => {
  assert.deepEqual(
    predictedWorkbenchLegend({
      predicted_legend: [
        { label: "Predicted cloud field", color: "#e6f1f8", description: "Generated cloud state." },
      ],
    }),
    [{ label: "Predicted cloud field", color: "#e6f1f8", description: "Generated cloud state." }],
  );
});

test("agreement stat helper finds the generated-vs-official delta stat", () => {
  assert.deepEqual(
    findWorkbenchAgreementStat([
      { label: "Cloud", value: "55%" },
      { label: "Cloud share delta", value: "+8 pp", help: "Generated minus official cloud share." },
    ]),
    { label: "Cloud share delta", value: "+8 pp", help: "Generated minus official cloud share." },
  );
});

test("sarah site delta stat reports generated minus official site value", () => {
  assert.deepEqual(buildSarahSiteDeltaStat({ predictedValue: 312.4, officialValue: 320.0 }), {
    label: "Site SIS delta",
    value: "-7.6 W m-2",
    help: "Generated minus official selected-site SIS. Smaller absolute values mean the generated SARAH context is closer to the official benchmark.",
  });
});
