import React, { useEffect, useRef, useState } from "react";
import { Clock } from "lucide-react";
import {
  computeServerOffsetMs,
  formatTimer,
  getRemainingSeconds,
} from "../lib/format";

const SIZE_CLASSES = {
  sm: "text-sm px-2.5 py-1 gap-1.5",
  md: "text-lg px-3 py-1.5 gap-2",
  lg: "text-2xl px-4 py-2 gap-2.5",
  xl: "text-4xl px-5 py-2.5 gap-3",
};

const ICON_SIZES = {
  sm: "w-3.5 h-3.5",
  md: "w-4 h-4",
  lg: "w-5 h-5",
  xl: "w-7 h-7",
};

/**
 * Таймер обратного отсчёта с синхронизацией по `server_time`.
 *
 * @param {object} props
 * @param {string | null | undefined} props.endsAt - ISO-8601 UTC время окончания
 * @param {string | null | undefined} props.serverTime - ISO-8601 UTC текущее время сервера
 * @param {number | null | undefined} [props.serverOffsetMs] - предвычисленное смещение серверного времени (мс)
 * @param {number | null | undefined} [props.fallbackSeconds] - статичное время в секундах, если endsAt не задан
 * @param {string} [props.label] - подпись рядом или над таймером
 * @param {number} [props.urgentThreshold=60] - порог в секундах для тревожной подсветки
 * @param {"sm" | "md" | "lg" | "xl"} [props.size="md"]
 * @param {boolean} [props.showIcon=true]
 * @param {() => void} [props.onExpire] - вызывается один раз при достижении 0
 * @param {string} [props.className]
 */
export default function CountdownTimer({
  endsAt,
  serverTime,
  serverOffsetMs = null,
  fallbackSeconds = null,
  label = "",
  urgentThreshold = 60,
  size = "md",
  showIcon = true,
  onExpire,
  className = "",
}) {
  const resolveOffset = () =>
    typeof serverOffsetMs === "number" && Number.isFinite(serverOffsetMs)
      ? serverOffsetMs
      : computeServerOffsetMs(serverTime);

  const offsetRef = useRef(resolveOffset());
  const expiredNotifiedRef = useRef(false);

  const calcSeconds = () => {
    if (endsAt) {
      return getRemainingSeconds(endsAt, offsetRef.current);
    }
    if (fallbackSeconds != null) {
      return Math.max(0, Math.floor(Number(fallbackSeconds) || 0));
    }
    return 0;
  };

  const [remaining, setRemaining] = useState(calcSeconds);

  useEffect(() => {
    if (typeof serverOffsetMs === "number" && Number.isFinite(serverOffsetMs)) {
      offsetRef.current = serverOffsetMs;
    } else if (serverTime) {
      offsetRef.current = computeServerOffsetMs(serverTime);
    }
    setRemaining(calcSeconds());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverOffsetMs, serverTime, endsAt, fallbackSeconds]);

  useEffect(() => {
    expiredNotifiedRef.current = false;
  }, [endsAt]);

  useEffect(() => {
    if (!endsAt) return undefined;

    const tick = () => {
      const next = getRemainingSeconds(endsAt, offsetRef.current);
      setRemaining(next);
      if (next <= 0 && !expiredNotifiedRef.current) {
        expiredNotifiedRef.current = true;
        if (typeof onExpire === "function") {
          onExpire();
        }
      }
    };

    tick();
    const timerId = window.setInterval(tick, 250);
    return () => window.clearInterval(timerId);
  }, [endsAt, onExpire]);

  const isUrgent = Boolean(endsAt) && remaining > 0 && remaining <= urgentThreshold;
  const isZero = Boolean(endsAt) && remaining === 0;

  const toneClass = isUrgent
    ? "bg-red-500/15 border-red-500/50 text-red-300 shadow-[0_0_20px_rgba(239,68,68,0.2)]"
    : isZero
      ? "bg-slate-800/80 border-slate-700 text-slate-400"
      : "bg-slate-900/85 border-slate-700/80 text-slate-100";

  return (
    <div
      className={`inline-flex items-center rounded-xl border font-mono font-bold tabular-nums tracking-tight transition-colors ${SIZE_CLASSES[size] || SIZE_CLASSES.md} ${toneClass} ${className}`}
    >
      {showIcon && (
        <Clock
          className={`${ICON_SIZES[size] || ICON_SIZES.md} shrink-0 ${
            isUrgent ? "text-red-400 animate-pulse" : "text-slate-400"
          }`}
        />
      )}
      {label && (
        <span className="font-sans font-medium text-xs uppercase tracking-wider text-slate-400 mr-1">
          {label}
        </span>
      )}
      <span>{formatTimer(remaining)}</span>
    </div>
  );
}
