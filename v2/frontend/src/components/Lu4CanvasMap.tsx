import { useCallback, useEffect, useRef, useState } from "react";
import { Minus, Plus, RotateCcw } from "lucide-react";
import { DungeonOverlay } from "../api/client";

export interface MapRaidMarker {
  id: number;
  name: string;
  level: number;
  x: number;
  y: number;
  epic?: boolean;
  status: "alive" | "killed" | "window" | "unknown";
}

interface Lu4CanvasMapProps {
  mapImageUrl?: string;
  mapWidth?: number;
  mapHeight?: number;
  dungeons?: Record<string, DungeonOverlay>;
  activeDungeonSlugs?: string[];
  points?: Array<[number, number]>;
  probablePoints?: Array<[number, number]>;
  raidMarkers?: MapRaidMarker[];
  selectedBossId?: number | null;
  focusTarget?: { x: number; y: number; zoom?: number; seq?: number } | null;
  onSelectBoss?: (bossId: number) => void;
  heightClass?: string;
}

export function Lu4CanvasMap({
  mapImageUrl = "/maps/map-lu4.webp",
  mapWidth = 3072,
  mapHeight = 4096,
  dungeons = {},
  activeDungeonSlugs = [],
  points = [],
  probablePoints = [],
  raidMarkers = [],
  selectedBossId = null,
  focusTarget = null,
  onSelectBoss,
  heightClass = "h-[520px]",
}: Lu4CanvasMapProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const worldImgRef = useRef<HTMLImageElement | null>(null);
  const dungeonImgCacheRef = useRef<Record<string, HTMLImageElement>>({});
  const [worldLoaded, setWorldLoaded] = useState(false);
  const [dungeonVersion, setDungeonVersion] = useState(0);

  // Camera transform: screen = world * scale + offset
  const camRef = useRef({ x: 0, y: 0, scale: 0.25 });
  const dragRef = useRef<{ active: boolean; moved: boolean; startX: number; startY: number; camX: number; camY: number }>({
    active: false,
    moved: false,
    startX: 0,
    startY: 0,
    camX: 0,
    camY: 0,
  });

  const resetView = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const fitScale = Math.min(canvas.width / mapWidth, canvas.height / mapHeight);
    camRef.current = {
      scale: fitScale || 0.2,
      x: (canvas.width - mapWidth * (fitScale || 0.2)) / 2,
      y: (canvas.height - mapHeight * (fitScale || 0.2)) / 2,
    };
  }, [mapHeight, mapWidth]);

  // Load world map image
  useEffect(() => {
    const img = new Image();
    img.onload = () => {
      worldImgRef.current = img;
      setWorldLoaded(true);
    };
    img.src = mapImageUrl;
  }, [mapImageUrl]);

  // Preload active dungeon floorplan images
  useEffect(() => {
    for (const slug of activeDungeonSlugs) {
      const d = dungeons[slug];
      if (!d || !d.imageUrl || dungeonImgCacheRef.current[slug]) continue;
      const img = new Image();
      img.onload = () => setDungeonVersion((v) => v + 1);
      img.src = d.imageUrl;
      dungeonImgCacheRef.current[slug] = img;
    }
  }, [activeDungeonSlugs, dungeons]);

  // Focus camera on target when requested
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !focusTarget) return;
    const z = focusTarget.zoom ?? 0.95;
    camRef.current = {
      scale: z,
      x: canvas.width / 2 - focusTarget.x * z,
      y: canvas.height / 2 - focusTarget.y * z,
    };
    setDungeonVersion((v) => v + 1);
  }, [focusTarget]);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const { x: camX, y: camY, scale } = camRef.current;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#090d14";
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    ctx.save();
    ctx.translate(camX, camY);
    ctx.scale(scale, scale);

    // 1. World Map
    if (worldImgRef.current) {
      ctx.drawImage(worldImgRef.current, 0, 0, mapWidth, mapHeight);
    }

    // 2. Dungeon floorplan overlays (at exact giran.info bounds)
    for (const slug of activeDungeonSlugs) {
      const d = dungeons[slug];
      const img = dungeonImgCacheRef.current[slug];
      if (d && img && img.complete && img.naturalWidth > 0) {
        ctx.save();
        ctx.strokeStyle = "rgba(250, 204, 21, 0.9)";
        ctx.lineWidth = Math.max(1.5, 2.5 / scale);
        ctx.drawImage(img, d.x, d.y, d.w, d.h);
        ctx.strokeRect(d.x, d.y, d.w, d.h);
        ctx.restore();
      }
    }

    // 3. Probable mob spawn points (amber/translucent)
    if (probablePoints.length > 0) {
      const rProb = Math.max(3.5, Math.min(9, 4.5 / scale));
      ctx.fillStyle = "rgba(251, 191, 36, 0.48)";
      for (const [px, py] of probablePoints) {
        ctx.beginPath();
        ctx.arc(px, py, rProb, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // 4. Exact mob spawn points (bright crimson + white ring)
    if (points.length > 0) {
      const rExact = Math.max(4.5, Math.min(12, 6 / scale));
      for (const [px, py] of points) {
        ctx.beginPath();
        ctx.arc(px, py, rExact, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(239, 68, 68, 0.92)";
        ctx.fill();
        ctx.lineWidth = Math.max(1, 1.5 / scale);
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      }
    }

    // 5. Raid Boss pins
    for (const rb of raidMarkers) {
      const isSelected = selectedBossId === rb.id;
      const pinR = (isSelected ? 9 : rb.epic ? 7.5 : 5.5) / Math.max(0.22, scale);
      const color =
        rb.status === "alive"
          ? "#22c55e"
          : rb.status === "killed"
            ? "#ef4444"
            : rb.status === "window"
              ? "#f59e0b"
              : rb.epic
                ? "#eab308"
                : "#a855f7";

      ctx.beginPath();
      ctx.arc(rb.x, rb.y, pinR, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.lineWidth = Math.max(1.2, (isSelected ? 3 : 1.6) / scale);
      ctx.strokeStyle = isSelected ? "#ffffff" : "#0b0e14";
      ctx.stroke();

      if (isSelected || scale >= 0.65 || rb.epic) {
        ctx.font = `bold ${Math.max(11, Math.round(12 / scale))}px sans-serif`;
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "rgba(0,0,0,0.85)";
        ctx.lineWidth = Math.max(2, 3 / scale);
        const label = `${rb.name} (${rb.level})`;
        ctx.strokeText(label, rb.x + pinR + 4 / scale, rb.y + 4 / scale);
        ctx.fillText(label, rb.x + pinR + 4 / scale, rb.y + 4 / scale);
      }
    }

    ctx.restore();
  }, [activeDungeonSlugs, dungeons, mapHeight, mapWidth, points, probablePoints, raidMarkers, selectedBossId]);

  // Resize canvas to container cleanly & draw
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const syncSize = () => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        const firstInit = canvas.width === 300 && canvas.height === 150;
        canvas.width = Math.round(rect.width);
        canvas.height = Math.round(rect.height);
        if (firstInit && !focusTarget) {
          resetView();
        }
        draw();
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [draw, focusTarget, resetView]);

  useEffect(() => {
    draw();
  }, [draw, worldLoaded, dungeonVersion]);

  const zoomAt = (factor: number, screenX?: number, screenY?: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const cx = screenX ?? canvas.width / 2;
    const cy = screenY ?? canvas.height / 2;
    const cur = camRef.current;
    const nextScale = Math.min(3.5, Math.max(0.14, cur.scale * factor));
    const ratio = nextScale / cur.scale;
    camRef.current = {
      scale: nextScale,
      x: cx - (cx - cur.x) * ratio,
      y: cy - (cy - cur.y) * ratio,
    };
    draw();
  };

  return (
    <div className={`relative w-full overflow-hidden rounded-xl border ${heightClass}`} style={{ borderColor: "var(--border)", backgroundColor: "#090d14" }}>
      <canvas
        ref={canvasRef}
        className="h-full w-full cursor-grab active:cursor-grabbing"
        onWheel={(e) => {
          e.preventDefault();
          const rect = e.currentTarget.getBoundingClientRect();
          const factor = e.deltaY < 0 ? 1.18 : 0.85;
          zoomAt(factor, e.clientX - rect.left, e.clientY - rect.top);
        }}
        onMouseDown={(e) => {
          dragRef.current = {
            active: true,
            moved: false,
            startX: e.clientX,
            startY: e.clientY,
            camX: camRef.current.x,
            camY: camRef.current.y,
          };
        }}
        onMouseMove={(e) => {
          if (!dragRef.current.active) return;
          const dx = e.clientX - dragRef.current.startX;
          const dy = e.clientY - dragRef.current.startY;
          if (Math.abs(dx) > 3 || Math.abs(dy) > 3) dragRef.current.moved = true;
          camRef.current = { ...camRef.current, x: dragRef.current.camX + dx, y: dragRef.current.camY + dy };
          draw();
        }}
        onMouseUp={(e) => {
          const wasClick = dragRef.current.active && !dragRef.current.moved;
          dragRef.current.active = false;
          if (wasClick && onSelectBoss && raidMarkers.length > 0) {
            const rect = e.currentTarget.getBoundingClientRect();
            const sx = e.clientX - rect.left;
            const sy = e.clientY - rect.top;
            const { x: camX, y: camY, scale } = camRef.current;
            const wx = (sx - camX) / scale;
            const wy = (sy - camY) / scale;
            let bestId: number | null = null;
            let bestDist = 18 / scale;
            for (const rb of raidMarkers) {
              const d = Math.hypot(rb.x - wx, rb.y - wy);
              if (d <= bestDist) {
                bestDist = d;
                bestId = rb.id;
              }
            }
            if (bestId !== null) onSelectBoss(bestId);
          }
        }}
        onMouseLeave={() => {
          dragRef.current.active = false;
        }}
      />

      <div className="absolute right-3 top-3 flex flex-col gap-1.5">
        <button
          type="button"
          onClick={() => zoomAt(1.3)}
          className="rounded-lg border p-1.5 text-xs font-bold shadow"
          style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
          title="Наблизити"
        >
          <Plus className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => zoomAt(0.75)}
          className="rounded-lg border p-1.5 text-xs font-bold shadow"
          style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
          title="Віддалити"
        >
          <Minus className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => {
            resetView();
            draw();
          }}
          className="rounded-lg border p-1.5 text-xs font-bold shadow"
          style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
          title="Скинути огляд"
        >
          <RotateCcw className="h-4 w-4" />
        </button>
      </div>

      {activeDungeonSlugs.length > 0 && (
        <div
          className="absolute bottom-3 left-3 rounded-lg border px-2.5 py-1 text-[11px] font-semibold"
          style={{ backgroundColor: "rgba(11,14,20,0.85)", borderColor: "var(--gold)", color: "var(--gold)" }}
        >
          🗺️ Підземелля: {activeDungeonSlugs.map((s) => dungeons[s]?.name || s).join(", ")}
        </div>
      )}
    </div>
  );
}
