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
const MAX_ZOOM = 5;
const DRAG_THRESHOLD_PX = 5;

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
  const svgRef = useRef(null);
  const svgUid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const tricolorGradId = `tricolor-grad-${svgUid}`;
  const tricolorClipId = `tricolor-clip-${svgUid}`;
  const tricolorShimmerId = `tricolor-shimmer-${svgUid}`;

  const [transform, setTransform] = useState({ scale: 1, x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const dragStateRef = useRef({
    active: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    origX: 0,
    origY: 0,
    moved: false,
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

  // Ограничение смещения карты при панорамировании
  const clampTranslation = useCallback((x, y, scale) => {
    if (scale <= 1) return { x: 0, y: 0 };
    const maxOffsetX = ((scale - 1) * MAP_WIDTH) / 2 + 120;
    const maxOffsetY = ((scale - 1) * MAP_HEIGHT) / 2 + 80;
    return {
      x: clamp(x, -maxOffsetX, maxOffsetX),
      y: clamp(y, -maxOffsetY, maxOffsetY),
    };
  }, []);

  const zoomBy = useCallback(
    (factor, anchorSvgX = MAP_WIDTH / 2, anchorSvgY = MAP_HEIGHT / 2) => {
      setTransform((prev) => {
        const nextScale = clamp(prev.scale * factor, MIN_ZOOM, MAX_ZOOM);
        if (nextScale === prev.scale) return prev;
        if (nextScale === 1) return { scale: 1, x: 0, y: 0 };

        const ratio = nextScale / prev.scale;
        const dx = anchorSvgX - MAP_WIDTH / 2;
        const dy = anchorSvgY - MAP_HEIGHT / 2;
        const rawX = prev.x * ratio + dx * (1 - ratio);
        const rawY = prev.y * ratio + dy * (1 - ratio);
        const clamped = clampTranslation(rawX, rawY, nextScale);
        return { scale: nextScale, x: clamped.x, y: clamped.y };
      });
    },
    [clampTranslation]
  );

  const resetZoom = useCallback(() => {
    setTransform({ scale: 1, x: 0, y: 0 });
  }, []);

  // Непассивный обработчик колеса мыши для плавного зума к курсору
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;

    const handleWheel = (e) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;

      const relX = (e.clientX - rect.left) / rect.width;
      const relY = (e.clientY - rect.top) / rect.height;
      const anchorX = relX * MAP_WIDTH;
      const anchorY = relY * MAP_HEIGHT;

      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      zoomBy(factor, anchorX, anchorY);
    };

    el.addEventListener("wheel", handleWheel, { passive: false });
    return () => el.removeEventListener("wheel", handleWheel);
  }, [zoomBy]);

  const handlePointerDown = (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    if (e.target?.closest?.("[data-map-control='true']")) return;

    dragStateRef.current = {
      active: true,
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origX: transform.x,
      origY: transform.y,
      moved: false,
    };
  };

  const handlePointerMove = (e) => {
    const rect = containerRef.current?.getBoundingClientRect();
    if (rect) {
      setTooltipPos({
        x: e.clientX - rect.left,
        y: e.clientY - rect.top,
      });
    }

    const drag = dragStateRef.current;
    if (!drag.active || drag.pointerId !== e.pointerId) return;

    const dxScreen = e.clientX - drag.startX;
    const dyScreen = e.clientY - drag.startY;

    if (!drag.moved && Math.hypot(dxScreen, dyScreen) >= DRAG_THRESHOLD_PX) {
      drag.moved = true;
      setIsDragging(true);
    }

    if (drag.moved && rect && rect.width > 0 && rect.height > 0) {
      const svgScaleX = MAP_WIDTH / rect.width;
      const svgScaleY = MAP_HEIGHT / rect.height;
      const scaleFactor = Math.max(svgScaleX, svgScaleY);

      setTransform((prev) => {
        const clamped = clampTranslation(
          drag.origX + dxScreen * scaleFactor,
          drag.origY + dyScreen * scaleFactor,
          prev.scale
        );
        return { ...prev, x: clamped.x, y: clamped.y };
      });
    }
  };

  const handlePointerUp = () => {
    dragStateRef.current.active = false;
    setIsDragging(false);
  };

  const handleRegionClickInternal = (regionId) => {
    if (dragStateRef.current.moved) return;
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

  // Матрица трансформации SVG-группы относительно центра карты
  const cx = MAP_WIDTH / 2;
  const cy = MAP_HEIGHT / 2;
  const groupTransform = `translate(${cx + transform.x} ${cy + transform.y}) scale(${transform.scale}) translate(${-cx} ${-cy})`;
  const invScale = 1 / Math.sqrt(transform.scale);

  return (
    <div
      ref={containerRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={handlePointerUp}
      onPointerLeave={() => {
        setHoveredId(null);
        handlePointerUp();
      }}
      onDoubleClick={(e) => {
        if (e.target === svgRef.current || e.target === containerRef.current) {
          resetZoom();
        }
      }}
      className={`relative w-full h-full overflow-hidden select-none rounded-2xl bg-slate-950/90 border border-slate-800/90 ${
        isDragging ? "cursor-grabbing" : transform.scale > 1 ? "cursor-grab" : "cursor-default"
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

        <g transform={groupTransform}>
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
                onMouseEnter={() => setHoveredId(region.id)}
                onMouseLeave={() =>
                  setHoveredId((prev) => (prev === region.id ? null : prev))
                }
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
                    strokeWidth={strokeWidth / Math.sqrt(transform.scale)}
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
                        strokeWidth={0.45 / Math.sqrt(transform.scale)}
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

      {/* Кнопки масштабирования (скрываются в режиме проектора) */}
      {mode !== "projector" && (
        <div
          data-map-control="true"
          className="absolute bottom-3 right-3 z-20 flex items-center gap-1 rounded-xl bg-slate-900/90 border border-slate-700/80 p-1 backdrop-blur-sm shadow-lg"
        >
          <button
            type="button"
            onClick={() => zoomBy(1.3)}
            title="Приблизить"
            className="p-1.5 rounded-lg text-slate-200 hover:bg-slate-800 transition-colors"
          >
            <Plus className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => zoomBy(1 / 1.3)}
            title="Отдалить"
            className="p-1.5 rounded-lg text-slate-200 hover:bg-slate-800 transition-colors"
          >
            <Minus className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={resetZoom}
            title="Сбросить масштаб"
            className="p-1.5 rounded-lg text-slate-300 hover:bg-slate-800 transition-colors"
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
