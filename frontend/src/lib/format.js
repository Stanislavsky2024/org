/**
 * Общие утилиты форматирования и синхронизации времени для фронтенда.
 */

export const STATUS_LABELS = {
  lobby: "Лобби",
  starting_selection: "Выбор стартовых регионов",
  playing: "Идёт битва",
  finished: "Игра завершена",
};

export const TRICOLOR_COLORS = {
  white: "#F8FAFC",
  blue: "#0039A6",
  red: "#D52B1E",
};

/**
 * Вычисляет смещение серверного времени относительно локальных часов (в мс).
 * @param {string | null | undefined} serverTimeIso
 * @returns {number}
 */
export function computeServerOffsetMs(serverTimeIso) {
  if (!serverTimeIso) return 0;
  const parsed = Date.parse(serverTimeIso);
  if (Number.isNaN(parsed)) return 0;
  return parsed - Date.now();
}

/**
 * Возвращает оставшееся количество секунд до `endsAtIso` с учётом смещения сервера.
 * @param {string | null | undefined} endsAtIso
 * @param {number} [serverOffsetMs=0]
 * @returns {number}
 */
export function getRemainingSeconds(endsAtIso, serverOffsetMs = 0) {
  if (!endsAtIso) return 0;
  const endMs = Date.parse(endsAtIso);
  if (Number.isNaN(endMs)) return 0;
  const nowServerMs = Date.now() + serverOffsetMs;
  return Math.max(0, Math.ceil((endMs - nowServerMs) / 1000));
}

/**
 * Форматирует секунды в строку MM:SS.
 * @param {number | null | undefined} totalSeconds
 * @returns {string}
 */
export function formatTimer(totalSeconds) {
  const safe = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

/**
 * Форматирует процент территорий (например, 12.5%).
 * @param {number | null | undefined} value
 * @returns {string}
 */
export function formatPercent(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return "0%";
  const rounded = Math.round(num * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded : rounded.toFixed(1)}%`;
}

/**
 * Форматирует ISO-дату в локальное время ЧЧ:ММ:СС.
 * @param {string | null | undefined} isoString
 * @returns {string}
 */
export function formatTimeHHMMSS(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/**
 * Собирает полное имя игрока из first_name и last_name.
 * @param {{ first_name?: string, last_name?: string } | null | undefined} player
 * @returns {string}
 */
export function formatPlayerName(player) {
  if (!player) return "Игрок";
  const parts = [player.first_name, player.last_name].filter(Boolean);
  return parts.length > 0 ? parts.join(" ") : "Игрок";
}

/**
 * Склонение русских существительных по числительному.
 * @param {number} count
 * @param {string} one - например "регион"
 * @param {string} few - например "региона"
 * @param {string} many - например "регионов"
 * @returns {string}
 */
export function pluralize(count, one, few, many) {
  const n = Math.abs(Math.floor(Number(count) || 0));
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 19) return many;
  const mod10 = n % 10;
  if (mod10 === 1) return one;
  if (mod10 >= 2 && mod10 <= 4) return few;
  return many;
}

/**
 * Преобразует HEX-цвет (#RRGGBB) в rgba(...).
 * @param {string | null | undefined} hex
 * @param {number} [alpha=1]
 * @returns {string}
 */
export function hexToRgba(hex, alpha = 1) {
  if (!hex || typeof hex !== "string") {
    return `rgba(148, 163, 184, ${alpha})`;
  }
  const clean = hex.replace("#", "").trim();
  if (clean.length !== 6) {
    return `rgba(148, 163, 184, ${alpha})`;
  }
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  if ([r, g, b].some((v) => Number.isNaN(v))) {
    return `rgba(148, 163, 184, ${alpha})`;
  }
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/**
 * Нормализует список команд в словарь { [teamId]: team }.
 * @param {Array<object> | Record<string, object> | null | undefined} teams
 * @returns {Record<string, object>}
 */
export function buildTeamsMap(teams) {
  if (!teams) return {};
  if (!Array.isArray(teams)) return teams;
  const map = {};
  for (const team of teams) {
    const id = team?.id ?? team?.team_id;
    if (id != null) {
      map[String(id)] = team;
    }
  }
  return map;
}
