import React, { useMemo } from "react";
import {
  Crown,
  Flag,
  Info,
  MapPin,
  Play,
  Radio,
  Skull,
  Swords,
  Trophy,
  Zap,
} from "lucide-react";
import { buildTeamsMap, formatTimeHHMMSS } from "../lib/format";

function getEventVisual(eventType) {
  switch (eventType) {
    case "region_captured":
      return {
        icon: Flag,
        badgeClass: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
      };
    case "duel_started":
      return {
        icon: Swords,
        badgeClass: "bg-orange-500/15 text-orange-300 border-orange-500/30",
      };
    case "start_locked":
      return {
        icon: MapPin,
        badgeClass: "bg-sky-500/15 text-sky-300 border-sky-500/30",
      };
    case "kaliningrad_started":
      return {
        icon: Zap,
        badgeClass: "bg-amber-500/20 text-amber-300 border-amber-400/40",
      };
    case "kaliningrad_won":
      return {
        icon: Crown,
        badgeClass: "bg-amber-400/20 text-amber-200 border-amber-400/50",
      };
    case "team_eliminated":
      return {
        icon: Skull,
        badgeClass: "bg-rose-500/15 text-rose-300 border-rose-500/30",
      };
    case "game_started":
      return {
        icon: Play,
        badgeClass: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
      };
    case "game_finished":
      return {
        icon: Trophy,
        badgeClass: "bg-amber-500/20 text-amber-300 border-amber-400/40",
      };
    default:
      return {
        icon: Info,
        badgeClass: "bg-slate-800 text-slate-300 border-slate-700",
      };
  }
}

/**
 * Лента игровых событий комнаты в реальном времени.
 *
 * @param {object} props
 * @param {Array<{ id?: number|string, event_type?: string, message: string, payload?: object, created_at?: string }>} [props.events=[]]
 * @param {Array<object> | Record<string, object>} [props.teams]
 * @param {number} [props.maxItems=30]
 * @param {string} [props.title="Лента событий"]
 * @param {string} [props.className]
 */
export default function EventFeed({
  events = [],
  teams,
  maxItems = 30,
  title = "Лента событий",
  className = "",
}) {
  const teamsMap = useMemo(() => buildTeamsMap(teams), [teams]);

  const visibleEvents = useMemo(() => {
    if (!Array.isArray(events)) return [];
    const sorted = [...events].sort((a, b) => {
      const timeA = a?.created_at ? Date.parse(a.created_at) : 0;
      const timeB = b?.created_at ? Date.parse(b.created_at) : 0;
      if (timeB !== timeA) return timeB - timeA;
      return (Number(b?.id) || 0) - (Number(a?.id) || 0);
    });
    return sorted.slice(0, maxItems);
  }, [events, maxItems]);

  return (
    <div
      className={`rounded-2xl bg-slate-900/85 border border-slate-800/90 flex flex-col overflow-hidden ${className}`}
    >
      <div className="px-4 py-3 border-b border-slate-800/90 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <Radio className="w-4 h-4 text-sky-400 shrink-0" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200 truncate">
            {title}
          </h2>
        </div>
        <span className="text-[11px] text-slate-500 tabular-nums shrink-0">
          {visibleEvents.length}
        </span>
      </div>

      <div className="overflow-y-auto p-2.5 space-y-1.5 flex-1">
        {visibleEvents.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">
            События появятся после начала игры
          </div>
        ) : (
          visibleEvents.map((ev, idx) => {
            const { icon: Icon, badgeClass } = getEventVisual(ev.event_type);
            const teamId = ev?.payload?.team_id ?? ev?.payload?.winner_team_id;
            const team = teamId != null ? teamsMap[String(teamId)] : null;
            const timeStr = formatTimeHHMMSS(ev.created_at);

            return (
              <div
                key={ev.id ?? `${ev.created_at || "ev"}-${idx}`}
                className="flex items-start gap-2.5 px-2.5 py-2 rounded-xl bg-slate-950/60 border border-slate-800/70"
              >
                <div
                  className={`w-6 h-6 rounded-lg border flex items-center justify-center shrink-0 mt-0.5 ${badgeClass}`}
                >
                  <Icon className="w-3.5 h-3.5" />
                </div>

                <div className="min-w-0 flex-1">
                  <p className="text-xs text-slate-200 leading-snug break-words">
                    {team && (
                      <span
                        className="inline-block w-2 h-2 rounded-full mr-1.5 align-middle"
                        style={{ backgroundColor: team.color }}
                      />
                    )}
                    {ev.message}
                  </p>
                  {timeStr && (
                    <span className="block text-[10px] font-mono text-slate-500 mt-0.5 tabular-nums">
                      {timeStr}
                    </span>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
