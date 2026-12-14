import React, { useMemo } from "react";
import { buildTeamsMap, hexToRgba } from "../lib/format";

const CELL_SIZES = {
  xs: "h-2 min-w-[14px] text-[8px] rounded-[3px]",
  sm: "h-4 min-w-[20px] text-[10px] rounded",
  md: "h-6 min-w-[28px] text-xs rounded-md",
  lg: "h-8 min-w-[38px] text-sm rounded-lg",
};

/**
 * Визуальная шкала контроля региона из L ячеек ([З, З, 0] / [0, К, К]).
 *
 * @param {object} props
 * @param {Array<number | string | null>} [props.scaleCells] - массив длины L из team_id или null
 * @param {number} [props.scaleLength=3] - длина шкалы L (используется как fallback, если scaleCells не передан)
 * @param {number | string | null} [props.scaleTeamId] - fallback team_id при отсутствии scaleCells
 * @param {number} [props.scaleValue=0] - fallback заполненность шкалы при отсутствии scaleCells
 * @param {Array<object> | Record<string, object>} [props.teams] - массив команд или словарь по team_id
 * @param {Record<string, object>} [props.teamsById] - алиас для словаря команд
 * @param {"xs" | "sm" | "md" | "lg"} [props.size="md"]
 * @param {boolean} [props.showLabels=true] - показывать первую букву команды или "0" в ячейках (для sm/md/lg)
 * @param {string} [props.className]
 */
export default function ControlScaleBar({
  scaleCells,
  scaleLength = 3,
  scaleTeamId = null,
  scaleValue = 0,
  teams,
  teamsById,
  size = "md",
  showLabels = true,
  className = "",
}) {
  const teamMap = useMemo(
    () => buildTeamsMap(teamsById || teams),
    [teamsById, teams]
  );

  const cells = useMemo(() => {
    if (Array.isArray(scaleCells) && scaleCells.length > 0) {
      return scaleCells;
    }
    const len = Math.max(1, Number(scaleLength) || 3);
    const val = Math.max(0, Math.min(len, Number(scaleValue) || 0));
    return Array.from({ length: len }, (_, idx) =>
      idx < val && scaleTeamId != null ? scaleTeamId : null
    );
  }, [scaleCells, scaleLength, scaleTeamId, scaleValue]);

  const sizeClass = CELL_SIZES[size] || CELL_SIZES.md;
  const renderText = showLabels && size !== "xs";

  return (
    <div
      className={`inline-flex items-center gap-1 select-none ${className}`}
      role="group"
      aria-label="Шкала контроля региона"
    >
      {cells.map((teamId, idx) => {
        const team = teamId != null ? teamMap[String(teamId)] : null;
        const filled = teamId != null;
        const color = team?.color || (filled ? "#64748B" : null);
        const initial = team?.name ? team.name.trim().charAt(0).toUpperCase() : "●";

        return (
          <div
            key={idx}
            title={team ? `Ячейка ${idx + 1}: ${team.name}` : `Ячейка ${idx + 1}: нейтральная`}
            style={
              filled
                ? {
                    backgroundColor: color,
                    borderColor: hexToRgba(color, 0.9),
                    boxShadow: `0 0 10px ${hexToRgba(color, 0.35)}`,
                  }
                : undefined
            }
            className={`flex-1 flex items-center justify-center font-bold border transition-all duration-300 ${sizeClass} ${
              filled
                ? "text-white"
                : "bg-slate-800/80 border-slate-600/70 text-slate-500"
            }`}
          >
            {renderText ? (filled ? initial : "0") : null}
          </div>
        );
      })}
    </div>
  );
}
