import React, { useMemo } from "react";
import { Award, Crown, Medal, Skull, Trophy, Users } from "lucide-react";
import {
  formatPercent,
  formatPlayerName,
  hexToRgba,
  pluralize,
} from "../lib/format";

const TOTAL_REGIONS = 82;

const RANK_STYLES = {
  1: "bg-amber-400/20 text-amber-300 border-amber-400/50",
  2: "bg-slate-300/15 text-slate-200 border-slate-400/40",
  3: "bg-orange-500/20 text-orange-300 border-orange-400/40",
};

/**
 * Двойной лидерборд: командный зачёт (кол-во и % территорий) и личный вклад (топ-3 внутри команды).
 *
 * @param {object} props
 * @param {Array<object>} props.teams - массив команд из RoomSnapshot.teams или game:finished leaderboard.teams
 * @param {boolean} [props.compact=false] - компактный режим для боковой панели
 * @param {number | string | null} [props.highlightTeamId=null] - подсветить конкретную команду
 * @param {string} [props.title="Лидерборд"]
 * @param {boolean} [props.showPersonal=true] - отображать топ-3 игроков внутри команд
 * @param {string} [props.className]
 */
export default function DualLeaderboard({
  teams = [],
  compact = false,
  highlightTeamId = null,
  title = "Лидерборд",
  showPersonal = true,
  className = "",
}) {
  const sortedTeams = useMemo(() => {
    const list = Array.isArray(teams) ? [...teams] : [];
    const hasExplicitRank = list.some((t) => typeof t?.rank === "number");

    list.sort((a, b) => {
      if (hasExplicitRank && typeof a.rank === "number" && typeof b.rank === "number") {
        return a.rank - b.rank;
      }
      const diffRegions = (b.regions_count || 0) - (a.regions_count || 0);
      if (diffRegions !== 0) return diffRegions;
      const elimDiff = Number(Boolean(a.is_eliminated)) - Number(Boolean(b.is_eliminated));
      if (elimDiff !== 0) return elimDiff;
      return (a.slot_index ?? 0) - (b.slot_index ?? 0);
    });

    return list.map((team, idx) => ({
      ...team,
      _id: team.id ?? team.team_id ?? idx,
      _rank: typeof team.rank === "number" ? team.rank : idx + 1,
    }));
  }, [teams]);

  if (sortedTeams.length === 0) {
    return (
      <div
        className={`rounded-2xl bg-slate-900/80 border border-slate-800 p-4 text-center text-sm text-slate-400 ${className}`}
      >
        Команды ещё не сформированы
      </div>
    );
  }

  return (
    <div
      className={`rounded-2xl bg-slate-900/85 border border-slate-800/90 flex flex-col overflow-hidden ${className}`}
    >
      <div className="px-4 py-3 border-b border-slate-800/90 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <Trophy className="w-4 h-4 text-amber-400 shrink-0" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200 truncate">
            {title}
          </h2>
        </div>
        <span className="text-[11px] text-slate-400 shrink-0">
          из {TOTAL_REGIONS} субъектов
        </span>
      </div>

      <div
        className={`overflow-y-auto ${
          compact ? "p-2.5 space-y-2" : "p-4 grid grid-cols-1 md:grid-cols-2 gap-3"
        }`}
      >
        {sortedTeams.map((team) => {
          const isHighlighted =
            highlightTeamId != null && String(team._id) === String(highlightTeamId);
          const count = Number(team.regions_count) || 0;
          const percent =
            team.regions_percent != null
              ? Number(team.regions_percent)
              : (count / TOTAL_REGIONS) * 100;
          const barWidth = Math.min(100, Math.max(0, percent));

          const topPlayers = Array.isArray(team.top_players)
            ? [...team.top_players]
                .sort(
                  (a, b) =>
                    (b.correct_answers || 0) - (a.correct_answers || 0) ||
                    (a.id ?? 0) - (b.id ?? 0)
                )
                .slice(0, 3)
            : Array.isArray(team.players)
              ? [...team.players]
                  .sort(
                    (a, b) =>
                      (b.correct_answers || 0) - (a.correct_answers || 0) ||
                      (a.id ?? 0) - (b.id ?? 0)
                  )
                  .slice(0, 3)
              : [];

          const rankBadgeClass =
            RANK_STYLES[team._rank] ||
            "bg-slate-800 text-slate-400 border-slate-700";

          return (
            <div
              key={team._id}
              style={{
                borderColor: isHighlighted
                  ? team.color
                  : hexToRgba(team.color, team.is_eliminated ? 0.18 : 0.32),
                background: team.is_eliminated
                  ? "rgba(15, 23, 42, 0.55)"
                  : `linear-gradient(135deg, ${hexToRgba(team.color, 0.11)} 0%, rgba(15, 23, 42, 0.85) 60%)`,
              }}
              className={`rounded-xl border transition-all ${
                compact ? "p-2.5" : "p-3.5"
              } ${team.is_eliminated ? "opacity-65" : ""}`}
            >
              {/* Командный зачёт */}
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className={`w-6 h-6 rounded-lg border text-xs font-bold flex items-center justify-center shrink-0 ${rankBadgeClass}`}
                  >
                    {team._rank === 1 && count > 0 ? (
                      <Crown className="w-3.5 h-3.5 text-amber-300" />
                    ) : (
                      team._rank
                    )}
                  </span>
                  <span
                    className="w-3 h-3 rounded-full shrink-0 ring-2 ring-white/15"
                    style={{ backgroundColor: team.color || "#64748B" }}
                  />
                  <span className="font-semibold text-slate-100 truncate text-sm">
                    {team.name}
                  </span>
                  {team.is_eliminated && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-medium px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 shrink-0">
                      <Skull className="w-2.5 h-2.5" />
                      Выбыла
                    </span>
                  )}
                </div>

                <div className="text-right shrink-0 tabular-nums">
                  <div className="text-sm font-bold text-white leading-tight">
                    {count}{" "}
                    <span className="text-[11px] font-normal text-slate-400">
                      {pluralize(count, "рег.", "рег.", "рег.")}
                    </span>
                  </div>
                  <div className="text-[11px] font-medium text-slate-300 leading-tight">
                    {formatPercent(percent)}
                  </div>
                </div>
              </div>

              {/* Полоса доли территорий */}
              <div className="mt-2 h-1.5 w-full rounded-full bg-slate-800/90 overflow-hidden">
                <div
                  className="h-full rounded-full transition-all duration-500"
                  style={{
                    width: `${barWidth}%`,
                    backgroundColor: team.color || "#64748B",
                  }}
                />
              </div>

              {/* Личный вклад: топ-3 игрока команды */}
              {showPersonal && (
                <div className="mt-2 pt-2 border-t border-slate-800/70">
                  {topPlayers.length === 0 ? (
                    <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
                      <Users className="w-3 h-3" />
                      <span>Нет участников</span>
                    </div>
                  ) : (
                    <ul className="space-y-1">
                      {topPlayers.map((player, pIdx) => (
                        <li
                          key={player.id ?? `${team._id}-${pIdx}`}
                          className="flex items-center justify-between gap-2 text-xs"
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            {pIdx === 0 ? (
                              <Award className="w-3 h-3 text-amber-400 shrink-0" />
                            ) : (
                              <Medal className="w-3 h-3 text-slate-500 shrink-0" />
                            )}
                            <span className="text-slate-300 truncate">
                              {formatPlayerName(player)}
                            </span>
                          </div>
                          <span
                            title="Правильных ответов"
                            className="font-mono text-[11px] font-semibold text-slate-200 tabular-nums shrink-0"
                          >
                            {player.correct_answers ?? 0}{" "}
                            <span className="text-slate-500 font-sans font-normal">
                              верн.
                            </span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
