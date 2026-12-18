import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Lock, Minus, Plus, RotateCcw, Swords } from "lucide-react";
import russiaMapData from "../data/russiaMapData.json";
import {
  buildTeamsMap,
  hexToRgba,
  TRICOLOR_COLORS,
} from "../lib/format";
import ControlScaleBar from "./ControlScaleBar";

const MAP_WIDTH = russiaMapData.width || 1344;
const MAP_HEIGHT = russiaMapData.height || 756;
const MAP_VIEWBOX = russiaMapData.viewBox || `0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`;

// Границы полос триколора вычислены по равной визуальной площади всех 82 субъектов РФ (33.29% / 33.30% / 33.40%)
const TRICOLOR_Y1 = 361; // 47.75% высоты viewBox (белый -> синий)
const TRICOLOR_Y2 = 503; // 66.53% высоты viewBox (синий -> красный)
const TRICOLOR_Y1_PCT = `${((TRICOLOR_Y1 / MAP_HEIGHT) * 100).toFixed(2)}%`;
const TRICOLOR_Y2_PCT = `${((TRICOLOR_Y2 / MAP_HEIGHT) * 100).toFixed(2)}%`;
const TRICOLOR_WAVE_SPAN_MS = 1850;

const MIN_ZOOM = 1;
const MAX_ZOOM = 6;
const DRAG_THRESHOLD_PX = 8;

const ALL_REGIONS = Object.values(russiaMapData.regions || {});
const MIN_CENTROID_X = Math.min(...ALL_REGIONS.map((r) => r.centroid?.[0] ?? 0));
const MAX_CENTROID_X = Math.max(...ALL_REGIONS.map((r) => r.centroid?.[0] ?? MAP_WIDTH));
const X_SPAN = Math.max(1, MAX_CENTROID_X - MIN_CENTROID_X);

function clamp(val, min, max) {
  return Math.min(max, Math.max(min, val));
}

/**
 * Интерактивная SVG-карта Российской Федерации (82 субъекта из `russiaMapData.json`;
 * Москва, Санкт-Петербург и Севастополь объединены с RU-MOS, RU-LEN и RU-CR).
 *
 * Поддерживает:
 * - тултип с названием субъекта, владельцем, прогрессом шкалы контроля и статусом дуэли;
 * - подсветку цветов команд-владельцев, доступных для выбора/атаки субъектов и заблокированных зон;
 * - индикацию активных дуэлей и мини-прогресса шкалы контроля поверх карты;
 * - плавный zoom/pan (колесо мыши, перетаскивание, кнопки управления вне режима проектора);
 * - финальную волновую анимацию перекраски всех 82 субъектов в цвета триколора РФ (с запада на восток).
 *
 * @typedef {object} RussiaMapProps
 * @property {object | null} [room] - Снапшот комнаты (`<RoomSnapshot>` из docs/PROTOCOL.md).
 * @property {Record<string, object> | Array<object> | null} [regionsMeta] - Дополнительный справочник регионов (например, из `GET /api/regions`). По умолчанию берутся данные из `russiaMapData.json`.
 * @property {"projector" | "player" | "admin" | "selection"} [mode="projector"] - Режим отображения карты. В режиме `"projector"` скрываются кнопки управления масштабом.
 * @property {number | string | null} [currentTeamId=null] - Идентификатор команды текущего игрока (для мягкой подсветки своих территорий и голосов).
 * @property {Array<string> | Set<string> | null} [selectableRegionIds=null] - Список или Set ID субъектов, доступных для выбора, атаки или защиты.
 * @property {(regionId: string, regionMeta: object) => void} [onRegionClick] - Обработчик клика по субъекту РФ.
 * @property {boolean} [showTricolor=false] - Включает финальную волновую анимацию перекраски всех 82 субъектов в цвета триколора РФ.
 * @property {string} [className] - Дополнительные CSS-классы для контейнера карты.
 *
 * @param {RussiaMapProps} props
 */
export default function RussiaMap({
  room = null,
  regionsMeta = null,
  mode = "projector",
  currentTeamId = null,
  selectableRegionIds = null,
  onRegionClick,
  showTricolor = false,
  className = "",
}) {
  const containerRef = useRef(null);
  const viewportRef = useRef(null);
  const svgRef = useRef(null);
  const svgUid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const tricolorGradId = `tricolor-grad-${svgUid}`;
  const tricolorClipId = `tricolor-clip-${svgUid}`;
  const tricolorShimmerId = `tricolor-shimmer-${svgUid}`;

  // GPU-трансформация хранится в ref для 60 FPS без перерисовок React на каждый кадр жеста
  const transformRef = useRef({ scale: 1, x: 0, y: 0 });
  const rafIdRef = useRef(null);
  const [uiScale, setUiScale] = useState(1);
  const [isDragging, setIsDragging] = useState(false);

  // Активные указатели (Pointer Events: мышь, 1 палец pan, 2 пальца pinch-to-zoom)
  const activePointersRef = useRef(new Map());
  const gestureRef = useRef({
    mode: "none", // "none" | "pan" | "pinch"
    startX: 0,
    startY: 0,
    lastX: 0,
    lastY: 0,
    lastMidX: 0,
    lastMidY: 0,
    lastDist: 0,
    suppressClick: false,
    suppressClickUntil: 0,
  });

  const [hoveredId, setHoveredId] = useState(null);
  const [tooltipPos, setTooltipPos] = useState({ x: 0, y: 0 });

  const teamsMap = useMemo(() => buildTeamsMap(room?.teams), [room?.teams]);

  const metaLookup = useMemo(() => {
    const map = {};
    for (const r of ALL_REGIONS) {
      map[r.id] = r;
    }
    if (Array.isArray(regionsMeta)) {
      for (const item of regionsMeta) {
        if (item?.id && map[item.id]) {
          map[item.id] = { ...map[item.id], ...item };
        }
      }
    } else if (regionsMeta && typeof regionsMeta === "object") {
      for (const [id, item] of Object.entries(regionsMeta)) {
        if (map[id]) {
          map[id] = { ...map[id], ...item };
        }
      }
    }
    return map;
  }, [regionsMeta]);

  const selectableSet = useMemo(() => {
    if (!selectableRegionIds) return null;
    if (selectableRegionIds instanceof Set) return selectableRegionIds;
    if (Array.isArray(selectableRegionIds)) return new Set(selectableRegionIds);
    return null;
  }, [selectableRegionIds]);

  const blockedSet = useMemo(() => {
    const blocked = room?.selection?.blocked_region_ids;
    if (!Array.isArray(blocked) || blocked.length === 0) return new Set();
    return new Set(blocked);
  }, [room?.selection?.blocked_region_ids]);

  const votesByRegion = useMemo(() => {
    const result = {};
    const votesByTeam = room?.selection?.votes_by_team;
    if (!votesByTeam || typeof votesByTeam !== "object") return result;

    for (const [teamId, regionVotes] of Object.entries(votesByTeam)) {
      if (!regionVotes || typeof regionVotes !== "object") continue;
      for (const [regionId, voterIds] of Object.entries(regionVotes)) {
        const count = Array.isArray(voterIds) ? voterIds.length : 0;
        if (count > 0) {
          if (!result[regionId]) result[regionId] = [];
          result[regionId].push({ teamId, count });
        }
      }
    }
    return result;
  }, [room?.selection?.votes_by_team]);

  const scaleLength = room?.config?.scale_length || 3;
  const roomRegions = room?.regions || {};
  const isKaliningradActive = room?.timers?.kaliningrad_status === "active";
  const isSelectionPhase =
    mode === "selection" || room?.status === "starting_selection";

  // Ограничение смещения карты в пикселях контейнера (origin 0 0), чтобы карту нельзя было увести за экран
  const clampTranslation = useCallback((x, y, scale) => {
    if (scale <= MIN_ZOOM) return { x: 0, y: 0 };
    const rect = containerRef.current?.getBoundingClientRect();
    const w = rect?.width || 800;
    const h = rect?.height || 500;
    const marginX = Math.min(48, w * 0.1);
    const marginY = Math.min(48, h * 0.1);
    const minX = w * (1 - scale) - marginX;
    const maxX = marginX;
    const minY = h * (1 - scale) - marginY;
    const maxY = marginY;
    return {
      x: clamp(x, minX, maxX),
      y: clamp(y, minY, maxY),
    };
  }, []);

  // Применяем GPU-трансформацию translate3d + scale через requestAnimationFrame
  const applyTransformNow = useCallback(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    const { x, y, scale } = transformRef.current;
    vp.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0) scale(${scale.toFixed(4)})`;
  }, []);

  const scheduleTransformRender = useCallback(() => {
    if (rafIdRef.current != null) return;
    rafIdRef.current = window.requestAnimationFrame(() => {
      rafIdRef.current = null;
      applyTransformNow();
    });
  }, [applyTransformNow]);

  useEffect(() => {
    applyTransformNow();
    return () => {
      if (rafIdRef.current != null) {
        window.cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
    };
  }, [applyTransformNow]);

  // Масштабирование относительно произвольной точки (fx, fy) в пикселях контейнера
  const zoomBy = useCallback(
    (factor, anchorClientX = null, anchorClientY = null) => {
      const rect = containerRef.current?.getBoundingClientRect();
      const w = rect?.width || 800;
      const h = rect?.height || 500;
      const fx = anchorClientX != null ? anchorClientX : w / 2;
      const fy = anchorClientY != null ? anchorClientY : h / 2;

      const prev = transformRef.current;
      const nextScale = clamp(prev.scale * factor, MIN_ZOOM, MAX_ZOOM);
      if (Math.abs(nextScale - prev.scale) < 0.0001) return;

      if (nextScale <= MIN_ZOOM) {
        transformRef.current = { scale: MIN_ZOOM, x: 0, y: 0 };
      } else {
        const ratio = nextScale / prev.scale;
        const rawX = fx - (fx - prev.x) * ratio;
        const rawY = fy - (fy - prev.y) * ratio;
        const clamped = clampTranslation(rawX, rawY, nextScale);
        transformRef.current = { scale: nextScale, x: clamped.x, y: clamped.y };
      }
      scheduleTransformRender();
      setUiScale(transformRef.current.scale);
    },
    [clampTranslation, scheduleTransformRender]
  );

  const resetZoom = useCallback(() => {
    transformRef.current = { scale: MIN_ZOOM, x: 0, y: 0 };
    scheduleTransformRender();
    setUiScale(MIN_ZOOM);
  }, [scheduleTransformRender]);

  // Изоляция жестов контейнера: колесо мыши (ПК), gesturestart/gesturechange (iOS Safari),
  // и непассивный touchmove (предотвращает скролл страницы и pull-to-refresh на iOS/Android)
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;

    const handleWheel = (e) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;

      const fx = e.clientX - rect.left;
      const fy = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      zoomBy(factor, fx, fy);
    };

    const preventSafariGesture = (e) => {
      e.preventDefault();
    };

    const handleTouchMove = (e) => {
      if (e.target?.closest?.("[data-map-control='true']")) return;
      e.preventDefault();
    };

    el.addEventListener("wheel", handleWheel, { passive: false });
    el.addEventListener("gesturestart", preventSafariGesture, { passive: false });
    el.addEventListener("gesturechange", preventSafariGesture, { passive: false });
    el.addEventListener("gestureend", preventSafariGesture, { passive: false });
    el.addEventListener("touchmove", handleTouchMove, { passive: false });
    return () => {
      el.removeEventListener("wheel", handleWheel);
      el.removeEventListener("gesturestart", preventSafariGesture);
      el.removeEventListener("gesturechange", preventSafariGesture);
      el.removeEventListener("gestureend", preventSafariGesture);
      el.removeEventListener("touchmove", handleTouchMove);
    };
  }, [zoomBy]);

  // Глобальные обработчики window для плавного pan/pinch без потери фокуса и без перехвата click у SVG <path>
  useEffect(() => {
    const handleWindowPointerMove = (e) => {
      const pointers = activePointersRef.current;
      if (!pointers.has(e.pointerId)) return;

      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const gesture = gestureRef.current;

      if (pointers.size >= 2) {
        const rect = containerRef.current?.getBoundingClientRect();
        if (!rect || rect.width <= 0 || rect.height <= 0) return;

        const iter = pointers.values();
        const p1 = iter.next().value;
        const p2 = iter.next().value;
        const midX = (p1.x + p2.x) / 2 - rect.left;
        const midY = (p1.y + p2.y) / 2 - rect.top;
        const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);

        if (gesture.mode !== "pinch" || gesture.lastDist <= 0) {
          gesture.mode = "pinch";
          gesture.lastMidX = midX;
          gesture.lastMidY = midY;
          gesture.lastDist = Math.max(dist, 1);
          gesture.suppressClick = true;
          setIsDragging(true);
          return;
        }

        const prev = transformRef.current;
        const factor = dist / Math.max(gesture.lastDist, 1);
        const nextScale = clamp(prev.scale * factor, MIN_ZOOM, MAX_ZOOM);
        const ratio = nextScale / prev.scale;

        // Одновременный зум относительно точки между пальцами + сдвиг (pan) за средней точкой
        const rawX = midX - (gesture.lastMidX - prev.x) * ratio;
        const rawY = midY - (gesture.lastMidY - prev.y) * ratio;
        const clamped =
          nextScale <= MIN_ZOOM
            ? { x: 0, y: 0 }
            : clampTranslation(rawX, rawY, nextScale);

        transformRef.current = { scale: nextScale, x: clamped.x, y: clamped.y };
        gesture.lastMidX = midX;
        gesture.lastMidY = midY;
        gesture.lastDist = Math.max(dist, 1);
        gesture.suppressClick = true;
        scheduleTransformRender();
        return;
      }

      if (pointers.size === 1 && gesture.mode === "pan") {
        const movedDist = Math.hypot(
          e.clientX - gesture.startX,
          e.clientY - gesture.startY
        );
        if (!gesture.suppressClick && movedDist >= DRAG_THRESHOLD_PX) {
          gesture.suppressClick = true;
          setIsDragging(true);
        }

        if (gesture.suppressClick) {
          const dx = e.clientX - gesture.lastX;
          const dy = e.clientY - gesture.lastY;
          gesture.lastX = e.clientX;
          gesture.lastY = e.clientY;

          const prev = transformRef.current;
          if (prev.scale > MIN_ZOOM) {
            const clamped = clampTranslation(prev.x + dx, prev.y + dy, prev.scale);
            transformRef.current = { ...prev, x: clamped.x, y: clamped.y };
            scheduleTransformRender();
          }
        }
      }
    };

    const handleWindowPointerEnd = (e) => {
      const pointers = activePointersRef.current;
      if (!pointers.has(e.pointerId)) return;

      pointers.delete(e.pointerId);
      const gesture = gestureRef.current;

      if (pointers.size === 1) {
        // Плавный переход 2 -> 1 палец: пересчитываем опорную точку для оставшегося пальца без рывка
        const remaining = pointers.values().next().value;
        gesture.mode = "pan";
        gesture.startX = remaining.x;
        gesture.startY = remaining.y;
        gesture.lastX = remaining.x;
        gesture.lastY = remaining.y;
        gesture.lastDist = 0;
        gesture.suppressClick = true;
        return;
      }

      if (pointers.size === 0) {
        if (gesture.suppressClick) {
          gesture.suppressClickUntil = Date.now() + 260;
        }
        gesture.mode = "none";
        gesture.lastDist = 0;
        setIsDragging(false);
        setUiScale(transformRef.current.scale);
      }
    };

    window.addEventListener("pointermove", handleWindowPointerMove, { passive: true });
    window.addEventListener("pointerup", handleWindowPointerEnd);
    window.addEventListener("pointercancel", handleWindowPointerEnd);
    return () => {
      window.removeEventListener("pointermove", handleWindowPointerMove);
      window.removeEventListener("pointerup", handleWindowPointerEnd);
      window.removeEventListener("pointercancel", handleWindowPointerEnd);
    };
  }, [clampTranslation, scheduleTransformRender]);

  const handlePointerDown = (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    if (e.target?.closest?.("[data-map-control='true']")) return;

    const pointers = activePointersRef.current;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    const gesture = gestureRef.current;

    if (e.pointerType !== "mouse") {
      setHoveredId(null);
    }

    if (pointers.size === 1) {
      gesture.mode = "pan";
      gesture.startX = e.clientX;
      gesture.startY = e.clientY;
      gesture.lastX = e.clientX;
      gesture.lastY = e.clientY;
      gesture.lastDist = 0;
      gesture.suppressClick = false;
    } else if (pointers.size >= 2) {
      // Переход 1 -> 2 пальца: сразу фиксируем midpoint и distance без скачка
      const rect = containerRef.current?.getBoundingClientRect();
      const iter = pointers.values();
      const p1 = iter.next().value;
      const p2 = iter.next().value;
      gesture.mode = "pinch";
      gesture.lastMidX = (p1.x + p2.x) / 2 - (rect?.left || 0);
      gesture.lastMidY = (p1.y + p2.y) / 2 - (rect?.top || 0);
      gesture.lastDist = Math.max(Math.hypot(p2.x - p1.x, p2.y - p1.y), 1);
      gesture.suppressClick = true;
      setIsDragging(true);
    }
  };

  const handleContainerPointerMove = (e) => {
    if (e.pointerType !== "mouse") return;
    const rect = containerRef.current?.getBoundingClientRect();
    if (rect) {
      setTooltipPos({
        x: e.clientX - rect.left,
        y: e.clientY - rect.top,
      });
    }
  };

  const handleRegionClickInternal = (regionId) => {
    if (
      gestureRef.current.suppressClick ||
      Date.now() < gestureRef.current.suppressClickUntil
    ) {
      return;
    }
    if (typeof onRegionClick !== "function") return;
    if (selectableSet && !selectableSet.has(regionId)) return;
    onRegionClick(regionId, metaLookup[regionId] || russiaMapData.regions[regionId]);
  };

  const hoveredMeta = hoveredId ? metaLookup[hoveredId] : null;
  const hoveredState = hoveredId ? roomRegions[hoveredId] : null;
  const hoveredOwner =
    hoveredState?.owner_team_id != null
      ? teamsMap[String(hoveredState.owner_team_id)]
      : null;

  // Координаты тултипа с защитой от выхода за границы контейнера
  const containerRect = containerRef.current?.getBoundingClientRect();
  const containerW = containerRect?.width || 800;
  const containerH = containerRect?.height || 500;
  const flipLeft = tooltipPos.x > containerW - 250;
  const flipUp = tooltipPos.y > containerH - 160;

  const invScale = 1 / Math.sqrt(uiScale);
  const isAtMinZoom = uiScale <= MIN_ZOOM + 0.01;
  const isAtMaxZoom = uiScale >= MAX_ZOOM - 0.01;

  return (
    <div
      ref={containerRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handleContainerPointerMove}
      onPointerLeave={() => {
        setHoveredId(null);
      }}
      onDoubleClick={(e) => {
        if (
          e.target === svgRef.current ||
          e.target === viewportRef.current ||
          e.target === containerRef.current
        ) {
          resetZoom();
        }
      }}
      style={{
        touchAction: "none",
        overscrollBehavior: "none",
        userSelect: "none",
        WebkitUserSelect: "none",
        WebkitTouchCallout: "none",
      }}
      className={`relative w-full h-full overflow-hidden select-none rounded-2xl bg-slate-950/90 border border-slate-800/90 ${
        isDragging ? "cursor-grabbing" : uiScale > MIN_ZOOM ? "cursor-grab" : "cursor-default"
      } ${className}`}
    >
      {/* Фоновая радиальная подсветка */}
      <div
        className="pointer-events-none absolute inset-0 opacity-60"
        style={{
          background:
            "radial-gradient(ellipse at 50% 45%, rgba(30, 58, 138, 0.22) 0%, rgba(2, 6, 23, 0) 70%)",
        }}
      />

      {/* GPU-ускоренный слой трансформации (translate3d + scale без лишних перерисовок React) */}
      <div
        ref={viewportRef}
        className="w-full h-full will-change-transform"
        style={{ transformOrigin: "0 0" }}
      >
        <svg
          ref={svgRef}
          viewBox={MAP_VIEWBOX}
          className="w-full h-full block"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label="Интерактивная карта субъектов Российской Федерации"
        >
        <defs>
          <filter id="region-glow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="2.5" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          <filter id="duel-glow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="3" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          {/* Единый равноплощадный градиент триколора РФ (y1=361, y2=503 по viewBox 0..756) */}
          <linearGradient
            id={tricolorGradId}
            gradientUnits="userSpaceOnUse"
            x1="0"
            y1="0"
            x2="0"
            y2={MAP_HEIGHT}
          >
            <stop offset="0%" stopColor={TRICOLOR_COLORS.white} />
            <stop offset={TRICOLOR_Y1_PCT} stopColor={TRICOLOR_COLORS.white} />
            <stop offset={TRICOLOR_Y1_PCT} stopColor={TRICOLOR_COLORS.blue} />
            <stop offset={TRICOLOR_Y2_PCT} stopColor={TRICOLOR_COLORS.blue} />
            <stop offset={TRICOLOR_Y2_PCT} stopColor={TRICOLOR_COLORS.red} />
            <stop offset="100%" stopColor={TRICOLOR_COLORS.red} />
          </linearGradient>
          {/* Диагональный световой блик (Фаза 3 финальной анимации) */}
          <linearGradient id={tricolorShimmerId} x1="0%" y1="0%" x2="100%" y2="25%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0" />
            <stop offset="42%" stopColor="#FFFFFF" stopOpacity="0.06" />
            <stop offset="50%" stopColor="#FFFFFF" stopOpacity="0.36" />
            <stop offset="58%" stopColor="#FFFFFF" stopOpacity="0.06" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0" />
          </linearGradient>
          {showTricolor && (
            <clipPath id={tricolorClipId}>
              {ALL_REGIONS.map((region) =>
                region.paths.map((d, idx) => (
                  <path key={`clip-${region.id}-${idx}`} d={d} />
                ))
              )}
            </clipPath>
          )}
        </defs>

        <g>
          {/* Слой 1: полигоны всех 82 субъектов РФ */}
          {ALL_REGIONS.map((region) => {
            const state = roomRegions[region.id] || null;
            const ownerTeam =
              state?.owner_team_id != null
                ? teamsMap[String(state.owner_team_id)]
                : null;
            const scaleTeam =
              state?.scale_team_id != null
                ? teamsMap[String(state.scale_team_id)]
                : null;

            const isHovered = hoveredId === region.id;
            const isSelectable = Boolean(selectableSet && selectableSet.has(region.id));
            const isBlocked = isSelectionPhase && blockedSet.has(region.id) && !ownerTeam;
            const isDuel = Boolean(state?.duel?.is_active);
            const isKaliningrad = region.id === "RU-KGD";
            const isOwnRegion =
              currentTeamId != null &&
              state?.owner_team_id != null &&
              String(state.owner_team_id) === String(currentTeamId);

            // Задержка волновой анимации триколора с запада на восток (Калининград -> Чукотка)
            const waveDelayMs = Math.round(
              (((region.centroid?.[0] ?? 0) - MIN_CENTROID_X) / X_SPAN) * TRICOLOR_WAVE_SPAN_MS
            );

            let fill = "#1E293B";
            let stroke = "#0F172A";
            let strokeWidth = 0.85;
            let fillOpacity = 1;
            let strokeOpacity = 1;
            let strokeDasharray;

            if (ownerTeam) {
              fill = ownerTeam.color || "#3B82F6";
              stroke = isOwnRegion ? "#F8FAFC" : "#0F172A";
              strokeWidth = isOwnRegion ? 1.15 : 0.85;
            } else if (scaleTeam && (state?.scale_value || 0) > 0) {
              fill = hexToRgba(scaleTeam.color, 0.32);
              stroke = scaleTeam.color;
              strokeWidth = 1.05;
            } else if (isKaliningrad) {
              fill = isKaliningradActive ? "#451A03" : "#1E293B";
              stroke = isKaliningradActive ? "#FBBF24" : "#F59E0B";
              strokeWidth = isKaliningradActive ? 1.8 : 1.1;
              strokeDasharray = isKaliningradActive ? undefined : "3 2";
            } else if (isBlocked) {
              fill = "#0F172A";
              stroke = "#1E293B";
              fillOpacity = 0.7;
            }

            if (showTricolor) {
              // Фаза 2: по мере прохождения волны внутренние границы команд мягко растворяются
              strokeOpacity = 0.1;
              fillOpacity = 1;
              strokeDasharray = undefined;
            } else {
              const isAttackableEnemy = isSelectable && Boolean(ownerTeam) && !isOwnRegion;
              const isDefendableOwn = isSelectable && isOwnRegion;

              if (isAttackableEnemy) {
                // Соседний вражеский субъект, доступный для атаки: контрастная обводка поверх любого цвета команды
                stroke = isHovered ? "#FFFFFF" : "#FBBF24";
                strokeWidth = isHovered ? 2.4 : 1.85;
                strokeDasharray = isHovered ? undefined : "4 2";
              } else if (isDefendableOwn) {
                stroke = isHovered ? "#FFFFFF" : "#FACC15";
                strokeWidth = isHovered ? 2.3 : 1.8;
              } else if (isSelectable) {
                stroke = isHovered ? "#FFFFFF" : "#38BDF8";
                strokeWidth = isHovered ? 2.1 : 1.45;
              } else if (isDuel) {
                stroke = "#FACC15";
                strokeWidth = 1.6;
              } else if (isHovered) {
                stroke = "#E2E8F0";
                strokeWidth = 1.6;
              }

              if (
                selectableSet &&
                !isSelectable &&
                !ownerTeam &&
                !isDuel &&
                mode === "player"
              ) {
                fillOpacity = 0.65;
              }
            }

            const clickable =
              typeof onRegionClick === "function" &&
              (!selectableSet || isSelectable) &&
              !showTricolor;

            return (
              <g
                key={region.id}
                onPointerEnter={(e) => {
                  if (e.pointerType === "mouse") setHoveredId(region.id);
                }}
                onPointerLeave={(e) => {
                  if (e.pointerType === "mouse") {
                    setHoveredId((prev) => (prev === region.id ? null : prev));
                  }
                }}
                onClick={() => handleRegionClickInternal(region.id)}
                className={clickable ? "cursor-pointer" : "cursor-default"}
              >
                {region.paths.map((d, idx) => (
                  <path
                    key={idx}
                    d={d}
                    fill={fill}
                    fillOpacity={fillOpacity}
                    stroke={stroke}
                    strokeOpacity={strokeOpacity}
                    strokeWidth={strokeWidth / Math.sqrt(uiScale)}
                    strokeLinejoin="round"
                    strokeDasharray={strokeDasharray}
                    filter={
                      !showTricolor && isHovered && isSelectable
                        ? "url(#region-glow)"
                        : undefined
                    }
                    style={{
                      transitionProperty: "fill, fill-opacity, stroke, stroke-opacity",
                      transitionDuration: showTricolor ? "650ms" : "220ms",
                      transitionTimingFunction: "ease-out",
                      transitionDelay: showTricolor ? `${waveDelayMs}ms` : "0ms",
                    }}
                  />
                ))}
              </g>
            );
          })}

          {/* Слой 1Б: финальное объединение РФ в единый равноплощадный триколор (Фазы 1-3) */}
          {showTricolor && (
            <g
              key={`tricolor-union-${room?.code || "default"}`}
              className="pointer-events-none tricolor-union-glow"
            >
              {ALL_REGIONS.map((region) => {
                const waveDelayMs = Math.round(
                  (((region.centroid?.[0] ?? 0) - MIN_CENTROID_X) / X_SPAN) * TRICOLOR_WAVE_SPAN_MS
                );
                return (
                  <g
                    key={`tricolor-${region.id}`}
                    className="tricolor-region-wave"
                    style={{ animationDelay: `${waveDelayMs}ms` }}
                  >
                    {region.paths.map((d, idx) => (
                      <path
                        key={idx}
                        d={d}
                        fill={`url(#${tricolorGradId})`}
                        stroke="rgba(255, 255, 255, 0.14)"
                        strokeWidth={0.45 / Math.sqrt(uiScale)}
                        strokeLinejoin="round"
                      />
                    ))}
                  </g>
                );
              })}

              {/* Фаза 3: мягкий диагональный световой блик по объединённому флагу */}
              <g clipPath={`url(#${tricolorClipId})`}>
                <rect
                  x={-160}
                  y={-80}
                  width={320}
                  height={MAP_HEIGHT + 160}
                  transform="skewX(-22)"
                  fill={`url(#${tricolorShimmerId})`}
                  className="tricolor-shimmer-bar"
                />
              </g>
            </g>
          )}

          {/* Слой 2: поверх карты — индикаторы дуэлей, мини-шкалы контроля, блокировки и голоса */}
          {!showTricolor &&
            ALL_REGIONS.map((region) => {
              const state = roomRegions[region.id];
              const [cxPos, cyPos] = region.centroid || [0, 0];

              const isDuel = Boolean(state?.duel?.is_active);
              const scaleValue = state?.scale_value || 0;
              const scaleCells = Array.isArray(state?.scale_cells)
                ? state.scale_cells
                : null;
              const isOwnedDamaged =
                state?.owner_team_id != null &&
                (scaleValue < scaleLength ||
                  state?.scale_team_id == null ||
                  String(state.scale_team_id) !== String(state.owner_team_id));
              const hasPartialScale =
                isOwnedDamaged ||
                (scaleValue > 0 &&
                  (scaleValue < scaleLength ||
                    (state?.scale_team_id != null &&
                      String(state.scale_team_id) !== String(state?.owner_team_id))));
              const showMiniScale = isDuel || hasPartialScale;
              const isLocked = Boolean(state?.is_locked);
              const regionVotes = isSelectionPhase ? votesByRegion[region.id] : null;
              const isKgdBlitz = region.id === "RU-KGD" && isKaliningradActive;

              if (!isDuel && !showMiniScale && !isLocked && !regionVotes && !isKgdBlitz) {
                return null;
              }

              const cellCount = scaleCells?.length || scaleLength;
              const cellW = 7;
              const cellH = 4;
              const gap = 1.5;
              const barW = cellCount * cellW + (cellCount - 1) * gap + 4;
              const barH = cellH + 4;

              return (
                <g
                  key={`overlay-${region.id}`}
                  transform={`translate(${cxPos} ${cyPos}) scale(${invScale})`}
                  className="pointer-events-none"
                >
                  {/* Пульсация блица Калининграда */}
                  {isKgdBlitz && (
                    <g>
                      <circle
                        r={16}
                        fill="rgba(251, 191, 36, 0.18)"
                        stroke="#FBBF24"
                        strokeWidth={1.6}
                        className="animate-capture-pulse"
                      />
                      <circle r={4.5} fill="#FBBF24" />
                    </g>
                  )}

                  {/* Индикатор активной дуэли */}
                  {isDuel && (
                    <g transform="translate(0, -6)" filter="url(#duel-glow)">
                      <circle
                        r={10.5}
                        fill="rgba(250, 204, 21, 0.22)"
                        stroke="#FACC15"
                        strokeWidth={1.4}
                        className="animate-capture-pulse"
                      />
                      <circle
                        r={6.5}
                        fill="#0F172A"
                        stroke="#FACC15"
                        strokeWidth={1.2}
                      />
                      <text
                        textAnchor="middle"
                        dominantBaseline="central"
                        fontSize="7.5"
                        fontWeight="700"
                        fill="#FDE047"
                      >
                        ⚔
                      </text>
                    </g>
                  )}

                  {/* Мини-шкала контроля */}
                  {showMiniScale && (
                    <g
                      transform={`translate(${-barW / 2}, ${isDuel ? 6 : -barH / 2})`}
                    >
                      <rect
                        width={barW}
                        height={barH}
                        rx={2.5}
                        fill="rgba(2, 6, 23, 0.88)"
                        stroke="rgba(148, 163, 184, 0.55)"
                        strokeWidth={0.7}
                      />
                      {Array.from({ length: cellCount }, (_, idx) => {
                        const cellTeamId = scaleCells
                          ? scaleCells[idx]
                          : idx < scaleValue
                            ? state?.scale_team_id
                            : null;
                        const cellTeam =
                          cellTeamId != null
                            ? teamsMap[String(cellTeamId)]
                            : null;
                        return (
                          <rect
                            key={idx}
                            x={2 + idx * (cellW + gap)}
                            y={2}
                            width={cellW}
                            height={cellH}
                            rx={1}
                            fill={cellTeam?.color || "#334155"}
                          />
                        );
                      })}
                    </g>
                  )}

                  {/* Значок постоянной блокировки (например, Калининград после блица) */}
                  {isLocked && !isDuel && (
                    <g transform="translate(0, -1)">
                      <circle
                        r={6}
                        fill="#0F172A"
                        stroke="#FBBF24"
                        strokeWidth={1.2}
                      />
                      <text
                        textAnchor="middle"
                        dominantBaseline="central"
                        fontSize="7"
                        fill="#FBBF24"
                      >
                        ★
                      </text>
                    </g>
                  )}

                  {/* Голоса команд в фазе выбора стартового субъекта */}
                  {regionVotes && regionVotes.length > 0 && (
                    <g transform={`translate(${-((regionVotes.length - 1) * 11) / 2}, 0)`}>
                      {regionVotes.map((v, vIdx) => {
                        const t = teamsMap[String(v.teamId)];
                        return (
                          <g key={v.teamId} transform={`translate(${vIdx * 11}, 0)`}>
                            <circle
                              r={5.5}
                              fill={t?.color || "#38BDF8"}
                              stroke="#0F172A"
                              strokeWidth={1.2}
                            />
                            <text
                              textAnchor="middle"
                              dominantBaseline="central"
                              fontSize="6.5"
                              fontWeight="700"
                              fill="#FFFFFF"
                            >
                              {v.count}
                            </text>
                          </g>
                        );
                      })}
                    </g>
                  )}
                </g>
              );
            })}
        </g>
        </svg>
      </div>

      {/* Кнопки масштабирования (скрываются в режиме проектора) */}
      {mode !== "projector" && (
        <div
          data-map-control="true"
          className="absolute bottom-3 right-3 z-20 flex items-center gap-1 rounded-xl bg-slate-900/90 border border-slate-700/80 p-1 backdrop-blur-sm shadow-lg"
        >
          <button
            type="button"
            disabled={isAtMaxZoom}
            onClick={() => zoomBy(1.35)}
            title="Приблизить"
            aria-label="Приблизить карту"
            className="p-2 sm:p-1.5 rounded-lg text-slate-200 hover:bg-slate-800 transition-colors disabled:opacity-35 disabled:cursor-not-allowed disabled:hover:bg-transparent"
          >
            <Plus className="w-4 h-4" />
          </button>
          <button
            type="button"
            disabled={isAtMinZoom}
            onClick={() => zoomBy(1 / 1.35)}
            title="Отдалить"
            aria-label="Отдалить карту"
            className="p-2 sm:p-1.5 rounded-lg text-slate-200 hover:bg-slate-800 transition-colors disabled:opacity-35 disabled:cursor-not-allowed disabled:hover:bg-transparent"
          >
            <Minus className="w-4 h-4" />
          </button>
          <button
            type="button"
            disabled={isAtMinZoom}
            onClick={resetZoom}
            title="Сбросить масштаб"
            aria-label="Сбросить масштаб карты"
            className="p-2 sm:p-1.5 rounded-lg text-slate-300 hover:bg-slate-800 transition-colors disabled:opacity-35 disabled:cursor-not-allowed disabled:hover:bg-transparent"
          >
            <RotateCcw className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Интерактивный тултип при наведении */}
      {hoveredMeta && !isDragging && (
        <div
          style={{
            left: flipLeft ? Math.max(12, tooltipPos.x - 236) : tooltipPos.x + 14,
            top: flipUp ? Math.max(12, tooltipPos.y - 124) : tooltipPos.y + 14,
          }}
          className="pointer-events-none absolute z-30 w-56 rounded-xl bg-slate-900/95 border border-slate-700/90 px-3 py-2.5 shadow-2xl backdrop-blur-md"
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <div className="text-xs font-bold text-white leading-snug">
                {hoveredMeta.name}
              </div>
              {hoveredMeta.federal_district && (
                <div className="text-[10px] text-slate-400 mt-0.5">
                  {hoveredMeta.federal_district}
                </div>
              )}
            </div>
            {hoveredState?.is_locked && (
              <Lock className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
            )}
          </div>

          {!showTricolor && (
            <div className="mt-2 pt-2 border-t border-slate-800 space-y-1.5">
              {/* Владелец */}
              <div className="flex items-center justify-between text-[11px]">
                <span className="text-slate-400">Контроль:</span>
                {hoveredOwner ? (
                  <span className="inline-flex items-center gap-1.5 font-semibold text-slate-100">
                    <span
                      className="w-2.5 h-2.5 rounded-full"
                      style={{ backgroundColor: hoveredOwner.color }}
                    />
                    {hoveredOwner.name}
                  </span>
                ) : (
                  <span className="text-slate-400">Нейтральный</span>
                )}
              </div>

              {/* Шкала контроля */}
              {hoveredState && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-400">Шкала:</span>
                  <ControlScaleBar
                    scaleCells={hoveredState.scale_cells}
                    scaleLength={scaleLength}
                    scaleTeamId={hoveredState.scale_team_id}
                    scaleValue={hoveredState.scale_value}
                    teamsById={teamsMap}
                    size="xs"
                    showLabels={false}
                    className="w-20"
                  />
                </div>
              )}

              {/* Активная дуэль */}
              {hoveredState?.duel?.is_active && (
                <div className="flex items-center gap-1.5 text-[11px] text-amber-300 font-medium pt-0.5">
                  <Swords className="w-3 h-3 shrink-0" />
                  <span>
                    Идёт дуэль (
                    {(hoveredState.duel.teams || [])
                      .map((tid) => teamsMap[String(tid)]?.name || `#${tid}`)
                      .join(" vs ")}
                    )
                  </span>
                </div>
              )}

              {/* Особая подпись для Калининграда */}
              {hoveredMeta.id === "RU-KGD" && (
                <div className="text-[10px] text-amber-300/90">
                  {hoveredState?.is_locked
                    ? "Разыгран в блице и закреплён навсегда"
                    : "Особый регион блица «Калининград»"}
                </div>
              )}

              {/* Подсказка доступности */}
              {selectableSet && selectableSet.has(hoveredMeta.id) && (
                <div
                  className={`text-[10px] font-semibold pt-0.5 ${
                    hoveredOwner ? "text-amber-300" : "text-sky-300"
                  }`}
                >
                  {isSelectionPhase
                    ? "Нажмите, чтобы проголосовать за старт"
                    : hoveredOwner &&
                        currentTeamId != null &&
                        String(hoveredOwner.id ?? hoveredState?.owner_team_id) ===
                          String(currentTeamId)
                      ? "Нажмите, чтобы защитить / восстановить"
                      : hoveredOwner
                        ? "Нажмите, чтобы атаковать регион соперника"
                        : "Нажмите, чтобы начать захват"}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
