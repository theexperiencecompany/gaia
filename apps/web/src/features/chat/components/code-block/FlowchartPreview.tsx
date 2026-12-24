import { Tooltip } from "@heroui/react";
import {
  Download01Icon,
  MoveIcon,
  RedoIcon,
  ZoomInAreaIcon,
  ZoomOutAreaIcon,
} from "@icons";
import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { recoverFromChunkError } from "@/lib/chunkErrorRecovery";

// Mermaid SDK init lives here, not CodeBlock, so it's only pulled into
// the bundle when this renders; combined with `dynamic({ ssr: false })`,
// this keeps mermaid (~1.3 MB) out of the SSR/Cloudflare-Worker bundle.
interface MermaidInstance {
  initialize: (config: object) => void;
  contentLoaded: () => void;
}
let mermaidInstance: MermaidInstance | null = null;
let mermaidInitPromise: Promise<MermaidInstance> | null = null;
function getMermaidInstance(): Promise<MermaidInstance> {
  if (mermaidInstance) return Promise.resolve(mermaidInstance);
  if (mermaidInitPromise) return mermaidInitPromise;
  mermaidInitPromise = import("mermaid")
    .then((mod) => {
      mod.default.initialize({
        startOnLoad: true,
        theme: "dark",
        flowchart: { useMaxWidth: true, htmlLabels: true, curve: "linear" },
        gantt: { useMaxWidth: false },
        journey: { useMaxWidth: false },
        timeline: { useMaxWidth: false },
        elk: { mergeEdges: false },
      });
      mermaidInstance = mod.default;
      return mermaidInstance;
    })
    .catch((error: unknown) => {
      mermaidInitPromise = null; // the next preview tries again
      throw error;
    });
  return mermaidInitPromise;
}

interface FlowchartPreviewProps {
  children: React.ReactNode;
}

const FlowchartPreview: React.FC<FlowchartPreviewProps> = ({ children }) => {
  const mermaidRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1.5);
  const [position, setPosition] = useState({ x: 0, y: 0 });
  const positionRef = useRef(position);
  const [isDragging, setIsDragging] = useState(false);
  const isDraggingRef = useRef(false);
  const startPositionRef = useRef({ x: 0, y: 0 });

  useEffect(() => {
    positionRef.current = position;
  }, [position]);

  // Load mermaid SDK once on mount and re-render the diagram when content
  // changes. This used to live in CodeBlock.tsx, which forced the mermaid
  // module into every server render.
  useEffect(() => {
    let cancelled = false;
    getMermaidInstance()
      .then((m) => {
        if (cancelled) return;
        m.contentLoaded();
      })
      .catch((error: unknown) => {
        if (recoverFromChunkError(error) === "reloading") return;
        console.error("Failed to load mermaid:", error);
      });
    return () => {
      cancelled = true;
    };
  }, [children]);

  const handleZoomIn = () => setScale((prev) => Math.min(prev + 0.1, 10));
  const handleZoomOut = () => setScale((prev) => Math.max(prev - 0.1, 0.5));
  const resetZoom = () => setScale(1.5);
  const resetPan = () => setPosition({ x: 0, y: 0 });

  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    isDraggingRef.current = true;
    setIsDragging(true);
    const prev = positionRef.current;
    startPositionRef.current = {
      x: e.clientX - prev.x,
      y: e.clientY - prev.y,
    };
  }, []);

  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (isDraggingRef.current) {
      setPosition({
        x: e.clientX - startPositionRef.current.x,
        y: e.clientY - startPositionRef.current.y,
      });
    }
  }, []);

  const handleMouseUp = useCallback(() => {
    isDraggingRef.current = false;
    setIsDragging(false);
  }, []);

  // Keyboard parity for pointer-driven pan: arrow keys nudge the diagram so
  // it's operable without a mouse. tabIndex here is exempted from
  // noNoninteractiveTabindex via a Biome override (biome.json) — WAI-ARIA APG canvas pattern, no native HTML equivalent.
  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    const PAN_STEP = 40;
    switch (e.key) {
      case "ArrowLeft":
        setPosition((prev) => ({ ...prev, x: prev.x + PAN_STEP }));
        break;
      case "ArrowRight":
        setPosition((prev) => ({ ...prev, x: prev.x - PAN_STEP }));
        break;
      case "ArrowUp":
        setPosition((prev) => ({ ...prev, y: prev.y + PAN_STEP }));
        break;
      case "ArrowDown":
        setPosition((prev) => ({ ...prev, y: prev.y - PAN_STEP }));
        break;
      default:
        return;
    }
    e.preventDefault();
  }, []);

  const handleDownload = () => {
    if (!mermaidRef.current) return;

    const svgData = new XMLSerializer().serializeToString(
      mermaidRef.current.querySelector("svg")!,
    );
    const svgBlob = new Blob([svgData], {
      type: "image/svg+xml;charset=utf-8",
    });
    const svgUrl = URL.createObjectURL(svgBlob);
    const downloadLink = document.createElement("a");

    downloadLink.href = svgUrl;
    downloadLink.download = "mermaid-diagram.svg";
    document.body.appendChild(downloadLink);
    downloadLink.click();
    document.body.removeChild(downloadLink);
    URL.revokeObjectURL(svgUrl);
  };

  const handleWheel = useCallback((e: WheelEvent) => {
    e.preventDefault();
    const delta = e.deltaY * -0.01;
    setScale((prevScale) => Math.min(Math.max(prevScale + delta, 0.5), 10));
  }, []);

  useEffect(() => {
    const element = mermaidRef.current;

    if (element) {
      element.addEventListener("wheel", handleWheel, { passive: false });

      return () => {
        element.removeEventListener("wheel", handleWheel);
      };
    }
    return undefined;
  }, [handleWheel]);

  return (
    <div className="relative h-[50vh] overflow-hidden bg-white p-4">
      {/* Pan/zoom viewport — a custom application region, not a button (drag
          is not click): focusable, arrow keys pan, buttons zoom/reset. */}
      <div
        className={`absolute top-0 left-0 h-full w-full ${isDragging ? "cursor-grabbing" : "cursor-grab"}`}
        role="application"
        aria-roledescription="diagram viewport"
        aria-label="Diagram viewport. Use the arrow keys to pan; zoom and reset are on the toolbar buttons."
        tabIndex={0}
        onKeyDown={handleKeyDown}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
      >
        <div
          ref={mermaidRef}
          className="mermaid absolute select-none"
          style={{
            transform: `scale(${scale}) translate(${position.x}px, ${position.y}px)`,
            transformOrigin: "0 0",
            // cursor: isDragging ? "grabbing" : "grab",
          }}
        >
          {String(children).replace(/\n$/, "")}
        </div>
      </div>
      <div className="absolute right-2 bottom-2 flex flex-col items-center gap-1">
        <Tooltip>
          <GaiaButton
            aria-label="Zoom out"
            variant="default-solid"
            size="sm"
            onPress={handleZoomOut}
            isIconOnly
          >
            <ZoomOutAreaIcon size={18} />
          </GaiaButton>
          <Tooltip.Content>Zoom Out</Tooltip.Content>
        </Tooltip>
        <Tooltip>
          <GaiaButton
            aria-label="Reset zoom"
            variant="default-solid"
            size="sm"
            onPress={resetZoom}
            isIconOnly
          >
            <RedoIcon width={18} height={18} />
          </GaiaButton>
          <Tooltip.Content>Reset Zoom</Tooltip.Content>
        </Tooltip>
        <Tooltip>
          <GaiaButton
            aria-label="Zoom in"
            variant="default-solid"
            size="sm"
            onPress={handleZoomIn}
            isIconOnly
          >
            <ZoomInAreaIcon size={18} />
          </GaiaButton>
          <Tooltip.Content>Zoom In</Tooltip.Content>
        </Tooltip>

        <Tooltip>
          <GaiaButton
            aria-label="Reset pan and zoom"
            variant="default-solid"
            size="sm"
            onPress={() => {
              resetPan();
              resetZoom();
            }}
            isIconOnly
          >
            <MoveIcon size={18} />
          </GaiaButton>
          <Tooltip.Content>Reset Pan &amp; Zoom</Tooltip.Content>
        </Tooltip>

        <Tooltip>
          <GaiaButton
            aria-label="Download diagram"
            variant="default-solid"
            size="sm"
            onPress={handleDownload}
            isIconOnly
          >
            <Download01Icon size={18} />
          </GaiaButton>
          <Tooltip.Content>Download Flowchart (.svg)</Tooltip.Content>
        </Tooltip>
      </div>
    </div>
  );
};

export default FlowchartPreview;
