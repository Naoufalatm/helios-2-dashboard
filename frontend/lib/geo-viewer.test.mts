import test from "node:test";
import assert from "node:assert/strict";

import {
  applyGeoViewControlAction,
  bboxToTransform,
  canUseInteractiveGeoViewer,
  clampViewBBox,
  computeGeoScaleBar,
  initialViewBBox,
  horizontalBBoxDistanceKm,
  panViewBBox,
  shouldHandleWheelZoom,
  zoomViewBBox,
} from "./geo-viewer.ts";

test("interactive geo viewer requires full bbox metadata", () => {
  assert.equal(canUseInteractiveGeoViewer(null), false);
  assert.equal(
    canUseInteractiveGeoViewer({
      zoom_enabled: true,
      preview_bbox: [-12, 34, 33, 63],
      default_view_bbox: [5.5, 47, 15.5, 55.1],
      max_view_bbox: [-12, 34, 33, 63],
    }),
    true,
  );
});

test("initial view bbox prefers the default Germany viewport", () => {
  assert.deepEqual(
    initialViewBBox([5.5, 47, 15.5, 55.1], [-12, 34, 33, 63]),
    [5.5, 47, 15.5, 55.1],
  );
});

test("wheel zoom requires a modifier so page scroll still works", () => {
  assert.equal(shouldHandleWheelZoom({ ctrlKey: false, metaKey: false }), false);
  assert.equal(shouldHandleWheelZoom({ ctrlKey: true, metaKey: false }), true);
  assert.equal(shouldHandleWheelZoom({ ctrlKey: false, metaKey: true }), true);
});

test("zooming clamps at the Europe context extent", () => {
  const maxBBox = [-12, 34, 33, 63] as const;
  const initialBBox = [5.5, 47, 15.5, 55.1] as const;
  const zoomedOut = zoomViewBBox([...initialBBox], [...maxBBox], 0.15, 0.5, 0.5);
  assert.deepEqual(zoomedOut, [...maxBBox]);
});

test("panning stays clamped inside the Europe context extent", () => {
  const maxBBox = [-12, 34, 33, 63] as const;
  const bbox = [5.5, 47, 15.5, 55.1] as const;
  const pannedFar = panViewBBox([...bbox], [...maxBBox], -8, -8);
  assert.deepEqual(pannedFar, clampViewBBox(pannedFar, [...maxBBox]));
  assert.ok(pannedFar[0] >= maxBBox[0]);
  assert.ok(pannedFar[1] >= maxBBox[1]);
  assert.ok(pannedFar[2] <= maxBBox[2]);
  assert.ok(pannedFar[3] <= maxBBox[3]);
});

test("bbox to transform zooms Germany inside a Europe preview", () => {
  const transform = bboxToTransform({
    previewBBox: [-12, 34, 33, 63],
    viewBBox: [5.5, 47, 15.5, 55.1],
    imageWidth: 1240,
    imageHeight: 800,
    stageWidth: 620,
    stageHeight: 400,
  });

  assert.ok(transform.scale > 1);
  assert.ok(Number.isFinite(transform.translateX));
  assert.ok(Number.isFinite(transform.translateY));
});

test("scale bar picks a stable kilometer step within the target width band", () => {
  const widthKm = horizontalBBoxDistanceKm([-12, 34, 33, 63]);
  const scaleBar = computeGeoScaleBar({
    viewBBox: [-12, 34, 33, 63],
    stageWidthPx: 620,
  });

  assert.ok(widthKm);
  assert.ok(scaleBar);
  assert.match(scaleBar?.label ?? "", /^\d[\d,]* km$/);
  assert.ok((scaleBar?.widthPx ?? 0) >= 124);
  assert.ok((scaleBar?.widthPx ?? 0) <= 200);
});

test("scale bar updates when the active bbox narrows", () => {
  const fullScale = computeGeoScaleBar({
    viewBBox: [-12, 34, 33, 63],
    stageWidthPx: 620,
  });
  const zoomedScale = computeGeoScaleBar({
    viewBBox: [5.5, 47, 15.5, 55.1],
    stageWidthPx: 620,
  });

  assert.ok(fullScale);
  assert.ok(zoomedScale);
  assert.ok((zoomedScale?.distanceKm ?? 0) < (fullScale?.distanceKm ?? 0));
});

test("zoom controls update and reset the Germany viewport", () => {
  const maxBBox = [-12, 34, 33, 63] as const;
  const defaultBBox = [5.5, 47, 15.5, 55.1] as const;

  const zoomedIn = applyGeoViewControlAction({
    action: "zoom_in",
    activeViewBBox: [...defaultBBox],
    defaultViewBBox: [...defaultBBox],
    maxViewBBox: [...maxBBox],
  });
  const zoomedOut = applyGeoViewControlAction({
    action: "zoom_out",
    activeViewBBox: [...zoomedIn],
    defaultViewBBox: [...defaultBBox],
    maxViewBBox: [...maxBBox],
  });
  const reset = applyGeoViewControlAction({
    action: "reset",
    activeViewBBox: [...zoomedOut],
    defaultViewBBox: [...defaultBBox],
    maxViewBBox: [...maxBBox],
  });

  assert.ok((zoomedIn[2] - zoomedIn[0]) < (defaultBBox[2] - defaultBBox[0]));
  assert.ok((zoomedOut[2] - zoomedOut[0]) > (zoomedIn[2] - zoomedIn[0]));
  assert.deepEqual(reset, [...defaultBBox]);
});

test("site-style bbox metadata stays interactive with local zoom and reset", () => {
  const siteBBox = [7.65, 46.05, 13.65, 51.05] as const;

  assert.equal(
    canUseInteractiveGeoViewer({
      zoom_enabled: true,
      preview_bbox: [...siteBBox],
      default_view_bbox: [...siteBBox],
      max_view_bbox: [...siteBBox],
    }),
    true,
  );

  const zoomedIn = applyGeoViewControlAction({
    action: "zoom_in",
    activeViewBBox: [...siteBBox],
    defaultViewBBox: [...siteBBox],
    maxViewBBox: [...siteBBox],
  });
  const reset = applyGeoViewControlAction({
    action: "reset",
    activeViewBBox: [...zoomedIn],
    defaultViewBBox: [...siteBBox],
    maxViewBBox: [...siteBBox],
  });

  assert.ok((zoomedIn[2] - zoomedIn[0]) < (siteBBox[2] - siteBBox[0]));
  assert.deepEqual(reset, [...siteBBox]);
});
