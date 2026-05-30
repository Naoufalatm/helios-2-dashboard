/* eslint-disable @next/next/no-img-element */
"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Minus, Move, Plus, RotateCcw } from "lucide-react";

import {
  applyGeoViewControlAction,
  bboxToTransform,
  canUseInteractiveGeoViewer,
  clampViewBBox,
  computeGeoScaleBar,
  initialViewBBox,
  panViewBBox,
  shouldHandleWheelZoom,
  zoomViewBBox,
} from "@/lib/geo-viewer";
import type { GeoBBox } from "@/lib/types";

interface GeoFrameLike {
  preview_bbox?: GeoBBox | null;
  default_view_bbox?: GeoBBox | null;
  max_view_bbox?: GeoBBox | null;
  zoom_enabled?: boolean | null;
}

interface GeoImageViewerProps {
  src: string;
  alt: string;
  frame?: GeoFrameLike | null;
  resetKey?: string;
  stageClassName?: string;
  imageClassName?: string;
  sharedViewBBox?: GeoBBox | null;
  onSharedViewBBoxChange?: (bbox: GeoBBox) => void;
}

interface PointerPoint {
  x: number;
  y: number;
}

function clampFraction(value: number) {
  return Math.min(Math.max(value, 0), 1);
}

function pointsDistance(left: PointerPoint, right: PointerPoint) {
  return Math.hypot(right.x - left.x, right.y - left.y);
}

function pointsMidpoint(left: PointerPoint, right: PointerPoint): PointerPoint {
  return {
    x: (left.x + right.x) / 2,
    y: (left.y + right.y) / 2,
  };
}

function bboxKey(bbox?: GeoBBox | null) {
  return bbox ? bbox.join(",") : "none";
}

function sameBBox(left?: GeoBBox | null, right?: GeoBBox | null) {
  return Boolean(
    left &&
      right &&
      left.length === right.length &&
      left.every((value, index) => value === right[index]),
  );
}

function stopStageInteraction(event: {
  stopPropagation: () => void;
  preventDefault?: () => void;
}) {
  event.stopPropagation();
}

export function GeoImageViewer({
  src,
  alt,
  frame,
  resetKey,
  stageClassName,
  imageClassName,
  sharedViewBBox,
  onSharedViewBBoxChange,
}: GeoImageViewerProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const activePointersRef = useRef(new Map<number, PointerPoint>());
  const panPointRef = useRef<PointerPoint | null>(null);
  const pinchDistanceRef = useRef<number | null>(null);
  const activeViewBBoxRef = useRef<GeoBBox | null>(null);
  const [stageSize, setStageSize] = useState({ width: 0, height: 0 });
  const [imageSize, setImageSize] = useState({ width: 0, height: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const [localViewState, setLocalViewState] = useState<{ key: string; bbox: GeoBBox | null }>({
    key: "",
    bbox: null,
  });

  const interactiveFrame = canUseInteractiveGeoViewer(frame) ? frame : null;
  const defaultViewBBox = interactiveFrame
    ? initialViewBBox(interactiveFrame.default_view_bbox, interactiveFrame.max_view_bbox)
    : null;
  const defaultViewBBoxKey = bboxKey(defaultViewBBox);
  const previewBBoxKey = bboxKey(interactiveFrame?.preview_bbox);
  const sharedViewBBoxKey = bboxKey(sharedViewBBox);
  const localViewKey = `${resetKey ?? src}|${defaultViewBBoxKey}|${previewBBoxKey}`;
  const localViewBBox = localViewState.key === localViewKey ? localViewState.bbox : defaultViewBBox;

  useEffect(() => {
    if (!interactiveFrame || !defaultViewBBox || !onSharedViewBBoxChange) {
      return;
    }
    if (!sharedViewBBox) {
      onSharedViewBBoxChange(defaultViewBBox);
    }
  }, [defaultViewBBoxKey, onSharedViewBBoxChange, resetKey, sharedViewBBox, sharedViewBBoxKey, interactiveFrame, defaultViewBBox]);

  const activeViewBBox = interactiveFrame
    ? sharedViewBBox ?? localViewBBox ?? defaultViewBBox
    : null;
  const controlBadgeLabel = interactiveFrame
    ? sameBBox(interactiveFrame.default_view_bbox, interactiveFrame.max_view_bbox)
      ? "Interactive zoom"
      : "Germany to Europe"
    : null;

  useEffect(() => {
    activeViewBBoxRef.current = activeViewBBox;
  }, [activeViewBBox]);

  useLayoutEffect(() => {
    if (!stageRef.current) {
      return;
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) {
        return;
      }
      setStageSize({
        width: entry.contentRect.width,
        height: entry.contentRect.height,
      });
    });
    observer.observe(stageRef.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!imageRef.current || !imageRef.current.complete) {
      return;
    }
    setImageSize({
      width: imageRef.current.naturalWidth,
      height: imageRef.current.naturalHeight,
    });
  }, [src]);

  function commitViewBBox(nextBBox: GeoBBox) {
    if (!interactiveFrame) {
      return;
    }
    const clamped = clampViewBBox(nextBBox, interactiveFrame.max_view_bbox);
    if (onSharedViewBBoxChange) {
      onSharedViewBBoxChange(clamped);
      return;
    }
    setLocalViewState({ key: localViewKey, bbox: clamped });
  }

  function stageFractions(clientX: number, clientY: number) {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      return { x: 0.5, y: 0.5 };
    }
    return {
      x: clampFraction((clientX - rect.left) / rect.width),
      y: clampFraction((clientY - rect.top) / rect.height),
    };
  }

  function handleZoom(factor: number, focalXFraction: number, focalYFraction: number) {
    if (!interactiveFrame || !activeViewBBoxRef.current) {
      return;
    }
    commitViewBBox(
      zoomViewBBox(
        activeViewBBoxRef.current,
        interactiveFrame.max_view_bbox,
        factor,
        focalXFraction,
        focalYFraction,
      ),
    );
  }

  function handleControlAction(action: "zoom_in" | "zoom_out" | "reset") {
    if (!interactiveFrame || !defaultViewBBox) {
      return;
    }
    commitViewBBox(
      applyGeoViewControlAction({
        action,
        activeViewBBox: activeViewBBoxRef.current ?? defaultViewBBox,
        defaultViewBBox,
        maxViewBBox: interactiveFrame.max_view_bbox,
      }),
    );
  }

  const transform =
    interactiveFrame &&
    activeViewBBox &&
    imageSize.width > 0 &&
    imageSize.height > 0 &&
    stageSize.width > 0 &&
    stageSize.height > 0
      ? bboxToTransform({
          previewBBox: interactiveFrame.preview_bbox,
          viewBBox: activeViewBBox,
          imageWidth: imageSize.width,
          imageHeight: imageSize.height,
          stageWidth: stageSize.width,
          stageHeight: stageSize.height,
        })
      : null;
  const scaleViewBBox = interactiveFrame ? activeViewBBox : frame?.preview_bbox ?? null;
  const scaleBar =
    imageSize.width > 0 &&
    imageSize.height > 0 &&
    stageSize.width > 0 &&
    stageSize.height > 0
      ? computeGeoScaleBar({
          viewBBox: scaleViewBBox,
          stageWidthPx: stageSize.width,
        })
      : null;

  return (
    <div
      ref={stageRef}
      className={`geo-image-stage${interactiveFrame ? " is-interactive" : ""}${isDragging ? " is-dragging" : ""}${stageClassName ? ` ${stageClassName}` : ""}`}
      onWheel={(event) => {
        if (!interactiveFrame) {
          return;
        }
        if (!shouldHandleWheelZoom(event)) {
          return;
        }
        event.preventDefault();
        const focal = stageFractions(event.clientX, event.clientY);
        handleZoom(event.deltaY < 0 ? 1.18 : 1 / 1.18, focal.x, focal.y);
      }}
      onPointerDown={(event) => {
        if (!interactiveFrame || !stageRef.current) {
          return;
        }
        stageRef.current.setPointerCapture(event.pointerId);
        activePointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        const pointerList = [...activePointersRef.current.values()];
        if (pointerList.length >= 2) {
          pinchDistanceRef.current = pointsDistance(pointerList[0], pointerList[1]);
          panPointRef.current = null;
          setIsDragging(false);
          return;
        }
        panPointRef.current = pointerList[0] ?? null;
      }}
      onPointerMove={(event) => {
        if (!interactiveFrame || stageSize.width <= 0 || stageSize.height <= 0) {
          return;
        }
        if (!activePointersRef.current.has(event.pointerId)) {
          return;
        }

        activePointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        const pointerList = [...activePointersRef.current.values()];

        if (pointerList.length >= 2) {
          event.preventDefault();
          const midpoint = pointsMidpoint(pointerList[0], pointerList[1]);
          const nextDistance = pointsDistance(pointerList[0], pointerList[1]);
          const previousDistance = pinchDistanceRef.current;
          if (previousDistance && nextDistance > 0) {
            const focal = stageFractions(midpoint.x, midpoint.y);
            handleZoom(nextDistance / previousDistance, focal.x, focal.y);
          }
          pinchDistanceRef.current = nextDistance;
          panPointRef.current = null;
          setIsDragging(false);
          return;
        }

        if (!panPointRef.current || !activeViewBBoxRef.current) {
          return;
        }

        const currentPoint = pointerList[0];
        const deltaX = currentPoint.x - panPointRef.current.x;
        const deltaY = currentPoint.y - panPointRef.current.y;
        if (deltaX || deltaY) {
          commitViewBBox(
            panViewBBox(
              activeViewBBoxRef.current,
              interactiveFrame.max_view_bbox,
              deltaX / Math.max(stageSize.width, 1),
              deltaY / Math.max(stageSize.height, 1),
            ),
          );
          setIsDragging(true);
        }
        panPointRef.current = currentPoint;
      }}
      onPointerUp={(event) => {
        activePointersRef.current.delete(event.pointerId);
        pinchDistanceRef.current =
          activePointersRef.current.size >= 2
            ? pointsDistance(...([...activePointersRef.current.values()].slice(0, 2) as [PointerPoint, PointerPoint]))
            : null;
        panPointRef.current = activePointersRef.current.size === 1 ? [...activePointersRef.current.values()][0] : null;
        if (!activePointersRef.current.size) {
          setIsDragging(false);
        }
        if (stageRef.current?.hasPointerCapture(event.pointerId)) {
          stageRef.current.releasePointerCapture(event.pointerId);
        }
      }}
      onPointerCancel={(event) => {
        activePointersRef.current.delete(event.pointerId);
        pinchDistanceRef.current = null;
        panPointRef.current = null;
        setIsDragging(false);
        if (stageRef.current?.hasPointerCapture(event.pointerId)) {
          stageRef.current.releasePointerCapture(event.pointerId);
        }
      }}
    >
      <img
        ref={imageRef}
        src={src}
        alt={alt}
        className={`geo-image${imageClassName ? ` ${imageClassName}` : ""}`}
        draggable={false}
        onLoad={(event) => {
          setImageSize({
            width: event.currentTarget.naturalWidth,
            height: event.currentTarget.naturalHeight,
          });
        }}
        style={
          transform
            ? {
                width: imageSize.width,
                height: imageSize.height,
                transform: `translate3d(${transform.translateX}px, ${transform.translateY}px, 0) scale(${transform.scale})`,
              }
            : undefined
        }
      />

      {scaleBar ? (
        <div className="geo-image-scale" aria-label={`Scale ${scaleBar.label}`}>
          <span className="geo-image-scale-label">{scaleBar.label}</span>
          <span
            className="geo-image-scale-bar"
            style={{ width: `${Math.round(scaleBar.widthPx)}px` }}
          />
        </div>
      ) : null}

      {interactiveFrame && defaultViewBBox ? (
        <div
          className="geo-image-controls"
          onPointerDown={stopStageInteraction}
          onPointerMove={stopStageInteraction}
          onPointerUp={stopStageInteraction}
          onClick={stopStageInteraction}
          onWheel={stopStageInteraction}
        >
          {controlBadgeLabel ? (
            <span className="geo-image-badge">
              <Move size={13} />
              {controlBadgeLabel}
            </span>
          ) : null}
          <div className="geo-image-control-row">
            <button type="button" className="geo-image-control-button" onClick={() => handleControlAction("zoom_in")} aria-label="Zoom in">
              <Plus size={14} />
            </button>
            <button type="button" className="geo-image-control-button" onClick={() => handleControlAction("zoom_out")} aria-label="Zoom out">
              <Minus size={14} />
            </button>
            <button
              type="button"
              className="geo-image-control-button reset"
              onClick={() => handleControlAction("reset")}
              aria-label="Reset Germany view"
            >
              <RotateCcw size={14} />
              <span>Reset</span>
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
