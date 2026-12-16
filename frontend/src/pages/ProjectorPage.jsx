import React, { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { QRCodeSVG } from "qrcode.react";
import {
  Crown,
  EyeOff,
  Lock,
  Radio,
  ShieldAlert,
  Swords,
  Trophy,
  Users,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import RussiaMap from "../components/RussiaMap";
import DualLeaderboard from "../components/DualLeaderboard";
import EventFeed from "../components/EventFeed";
import CountdownTimer from "../components/CountdownTimer";
import { getRoom } from "../lib/api";
import { createRoomSocket } from "../lib/socket";
import {
  buildTeamsMap,
  computeServerOffsetMs,
  pluralize,
  STATUS_LABELS,
} from "../lib/format";

function prependUniqueEvent(prevEvents, newEvent) {
  if (!newEvent) return prevEvents || [];
  const list = Array.isArray(prevEvents) ? prevEvents : [];
  if (newEvent.id != null && list.some((e) => e.id === newEvent.id)) {
    return list;
  }
  return [newEvent, ...list].slice(0, 60);
}

/**
 * Полноэкранный режим наблюдателя (проектор) по маршруту `/projector/:roomCode`.
 * Не содержит кнопок управления; синхронизируется с сервером через REST и Socket.IO.
 */
export default function ProjectorPage() {
  const { roomCode } = useParams();
  const normalizedCode = (roomCode || "").trim().toUpperCase();

  const [room, setRoom] = useState(null);
  const [serverTime, setServerTime] = useState(null);
  const [serverOffsetMs, setServerOffsetMs] = useState(0);
  const [finalLeaderboard, setFinalLeaderboard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState(null);
  const [socketConnected, setSocketConnected] = useState(false);

  const syncServerTime = (iso) => {
    if (!iso) return;
    setServerTime(iso);
    setServerOffsetMs(computeServerOffsetMs(iso));
  };

  // Первичная загрузка снапшота комнаты через общий REST-клиент
  useEffect(() => {
    if (!normalizedCode) {
      setErrorMessage("Не указан код комнаты");
      setLoading(false);
      return undefined;
    }

    const controller = new AbortController();
    setLoading(true);
    setErrorMessage(null);

    getRoom(normalizedCode, { signal: controller.signal })
      .then((data) => {
        if (data?.room) {
          setRoom(data.room);
          if (data.room.server_time) {
            syncServerTime(data.room.server_time);
          }
        }
        setLoading(false);
      })
      .catch((err) => {
        if (err?.name === "AbortError") return;
        setErrorMessage(err?.message || "Не удалось загрузить данные комнаты");
        setLoading(false);
      });

    return () => controller.abort();
  }, [normalizedCode]);

  // Подключение к Socket.IO через общую фабрику createRoomSocket
  useEffect(() => {
    if (!normalizedCode) return undefined;

    const socket = createRoomSocket({
      roomCode: normalizedCode,
      role: "projector",
    });

    socket.on("connect", () => {
      setSocketConnected(true);
    });

    socket.on("disconnect", () => {
      setSocketConnected(false);
    });

    socket.on("room:state", (snapshot) => {
      if (!snapshot) return;
      setRoom(snapshot);
      if (snapshot.server_time) {
        syncServerTime(snapshot.server_time);
      }
      setErrorMessage(null);
      setLoading(false);
    });

    socket.on("room:error", (err) => {
      if (err?.message) {
        setErrorMessage(err.message);
      }
    });

    socket.on("room:deleted", (payload) => {
      setRoom(null);
      setErrorMessage(payload?.message || "Комната была удалена администратором.");
    });

    socket.on("selection:voting_opened", (payload) => {
      if (payload?.server_time) {
        syncServerTime(payload.server_time);
      }
      setRoom((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          selection: {
            ...(prev.selection || {}),
            voting_open: Boolean(payload?.voting_open ?? true),
          },
        };
      });
    });

    socket.on("selection:updated", (payload) => {
      if (!payload) return;
      setRoom((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          selection: {
            ...(prev.selection || {}),
            votes_by_team: payload.votes_by_team ?? prev.selection?.votes_by_team ?? {},
            blocked_region_ids:
              payload.blocked_region_ids ?? prev.selection?.blocked_region_ids ?? [],
          },
          regions: payload.regions
            ? { ...(prev.regions || {}), ...payload.regions }
            : prev.regions,
          teams: Array.isArray(payload.teams) ? payload.teams : prev.teams,
          events: prependUniqueEvent(prev.events, payload.event),
        };
      });
    });

    socket.on("region:updated", (payload) => {
      if (!payload) return;
      setRoom((prev) => {
        if (!prev) return prev;
        const nextRegions = { ...(prev.regions || {}) };
        if (payload.region_id && payload.region) {
          nextRegions[payload.region_id] = payload.region;
        }
        return {
          ...prev,
          regions: nextRegions,
          teams: Array.isArray(payload.teams) ? payload.teams : prev.teams,
          events: prependUniqueEvent(prev.events, payload.event),
        };
      });
    });

    socket.on("kaliningrad:started", (payload) => {
      if (payload?.server_time) {
        syncServerTime(payload.server_time);
      }
      setRoom((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          timers: {
            ...(prev.timers || {}),
            kaliningrad_status: "active",
            kaliningrad_ends_at: payload?.ends_at ?? null,
          },
          kaliningrad_result: null,
        };
      });
    });

    socket.on("kaliningrad:ended", (payload) => {
      if (!payload) return;
      setRoom((prev) => {
        if (!prev) return prev;
        const nextRegions = { ...(prev.regions || {}) };
        if (payload.region) {
          nextRegions["RU-KGD"] = payload.region;
        }
        return {
          ...prev,
          timers: {
            ...(prev.timers || {}),
            kaliningrad_status: "finished",
            kaliningrad_ends_at: null,
          },
          regions: nextRegions,
          teams: Array.isArray(payload.teams) ? payload.teams : prev.teams,
          kaliningrad_result: {
            winner_team_id: payload.winner_team_id ?? null,
            scores: Array.isArray(payload.scores) ? payload.scores : [],
          },
          events: prependUniqueEvent(prev.events, payload.event),
        };
      });
    });

    socket.on("game:finished", (payload) => {
      if (!payload) return;
      if (payload.room) {
        setRoom(payload.room);
        if (payload.room.server_time) {
          syncServerTime(payload.room.server_time);
        }
      } else {
        setRoom((prev) => (prev ? { ...prev, status: "finished" } : prev));
      }
      if (payload.leaderboard) {
        setFinalLeaderboard(payload.leaderboard);
      }
    });

    return () => {
      socket.disconnect();
      setSocketConnected(false);
    };
  }, [normalizedCode]);

  const teamsMap = useMemo(() => buildTeamsMap(room?.teams), [room?.teams]);

  const activeDuelsCount = useMemo(() => {
    const regions = room?.regions || {};
    return Object.values(regions).filter((r) => r?.duel?.is_active).length;
  }, [room?.regions]);

  const totalPlayersCount = useMemo(() => {
    const inTeams = (room?.teams || []).reduce(
      (sum, t) => sum + (Array.isArray(t.players) ? t.players.length : 0),
      0
    );
    const unassigned = Array.isArray(room?.unassigned_players)
      ? room.unassigned_players.length
      : 0;
    return inTeams + unassigned;
  }, [room?.teams, room?.unassigned_players]);

  const joinUrl =
    typeof window !== "undefined"
      ? `${window.location.origin}/room/${normalizedCode}`
      : `/room/${normalizedCode}`;

  const status = room?.status || "lobby";
  const isFinished = status === "finished";
  const isLobby = status === "lobby";
  const isSelection = status === "starting_selection";
  const kaliningradStatus = room?.timers?.kaliningrad_status || "idle";
  const isKaliningradActive = kaliningradStatus === "active";
  const kaliningradResult =
    kaliningradStatus === "finished" ? room?.kaliningrad_result : null;

  const leaderboardTeams = finalLeaderboard?.teams || room?.teams || [];

  const winnerTeam = useMemo(() => {
    if (!isFinished || leaderboardTeams.length === 0) return null;
    const sorted = [...leaderboardTeams].sort((a, b) => {
      if (typeof a.rank === "number" && typeof b.rank === "number") {
        return a.rank - b.rank;
      }
      return (b.regions_count || 0) - (a.regions_count || 0);
    });
    return sorted[0] || null;
  }, [isFinished, leaderboardTeams]);

  if (loading && !room) {
    return (
      <div className="h-screen w-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center gap-3 p-6">
        <div className="w-10 h-10 rounded-full border-2 border-sky-400 border-t-transparent animate-spin" />
        <p className="text-sm text-slate-400">
          Подключение к экрану проектора комнаты {normalizedCode}...
        </p>
      </div>
    );
  }

  if (errorMessage && !room) {
    return (
      <div className="h-screen w-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center gap-3 p-6 text-center">
        <ShieldAlert className="w-12 h-12 text-rose-400" />
        <h1 className="text-xl font-bold">Не удалось открыть комнату {normalizedCode}</h1>
        <p className="text-sm text-slate-400 max-w-md">{errorMessage}</p>
      </div>
    );
  }

  return (
    <div className="min-h-screen lg:h-screen w-screen bg-slate-950 text-slate-100 flex flex-col lg:overflow-hidden">
      {/* Верхняя панель трансляции (без кнопок управления) */}
      <header className="shrink-0 px-5 py-3 border-b border-slate-800/90 bg-slate-950/95 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3.5 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-sky-500 via-blue-600 to-rose-600 flex items-center justify-center shadow-lg shadow-blue-950/60 shrink-0">
            <Trophy className="w-5 h-5 text-white" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2.5 flex-wrap">
              <h1 className="text-lg sm:text-xl font-extrabold tracking-tight text-white truncate">
                Гонка за регионами
              </h1>
              <span className="px-2.5 py-0.5 rounded-lg bg-slate-800 border border-slate-700 font-mono text-xs font-bold tracking-widest text-sky-300">
                {normalizedCode}
              </span>
            </div>
            <div className="flex items-center gap-3 text-xs text-slate-400 mt-0.5">
              <span className="inline-flex items-center gap-1.5">
                <Radio
                  className={`w-3 h-3 ${
                    isFinished ? "text-amber-400" : "text-emerald-400"
                  }`}
                />
                {STATUS_LABELS[status] || status}
              </span>
              <span className="inline-flex items-center gap-1">
                <Users className="w-3 h-3 text-slate-500" />
                {totalPlayersCount}{" "}
                {pluralize(totalPlayersCount, "участник", "участника", "участников")}
              </span>
              {activeDuelsCount > 0 && !isFinished && (
                <span className="inline-flex items-center gap-1 text-amber-300 font-medium">
                  <Swords className="w-3 h-3" />
                  {activeDuelsCount}{" "}
                  {pluralize(activeDuelsCount, "дуэль", "дуэли", "дуэлей")}
                </span>
              )}
              <span className="inline-flex items-center gap-1 text-[11px]">
                {socketConnected ? (
                  <>
                    <Wifi className="w-3 h-3 text-emerald-400" />
                    <span className="text-emerald-400/90">Live</span>
                  </>
                ) : (
                  <>
                    <WifiOff className="w-3 h-3 text-rose-400" />
                    <span className="text-rose-400/90">Переподключение…</span>
                  </>
                )}
              </span>
            </div>
          </div>
        </div>

        {/* Центральный / правый блок таймера */}
        <div className="flex items-center gap-3">
          {isSelection && (
            <div className="flex items-center gap-2">
              {room?.selection?.voting_open ? (
                <span className="px-3.5 py-2 rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-sm font-semibold">
                  Голосование за старт открыто
                </span>
              ) : (
                <CountdownTimer
                  endsAt={room?.timers?.selection_discussion_ends_at}
                  serverTime={serverTime}
                  serverOffsetMs={serverOffsetMs}
                  label="Обсуждение"
                  urgentThreshold={5}
                  size="lg"
                />
              )}
            </div>
          )}

          {status === "playing" && (
            <CountdownTimer
              endsAt={room?.timers?.game_ends_at}
              serverTime={serverTime}
              serverOffsetMs={serverOffsetMs}
              fallbackSeconds={room?.config?.duration_seconds ?? 1200}
              label="До финала"
              urgentThreshold={60}
              size="xl"
            />
          )}

          {isLobby && (
            <CountdownTimer
              endsAt={null}
              serverTime={serverTime}
              serverOffsetMs={serverOffsetMs}
              fallbackSeconds={room?.config?.duration_seconds ?? 1200}
              label="Длительность"
              size="lg"
            />
          )}

          {isFinished && (
            <div className="inline-flex items-center gap-2.5 px-4 py-2 rounded-xl bg-amber-500/15 border border-amber-400/50 text-amber-200">
              <Crown className="w-5 h-5 text-amber-300" />
              <span className="text-base font-bold tracking-tight">
                Финал — Итоги битвы
              </span>
            </div>
          )}
        </div>
      </header>

      {/* Баннер активного блица «Калининград» (чужие очки скрыты до kaliningrad:ended) */}
      {isKaliningradActive && !isFinished && (
        <div className="shrink-0 px-5 py-3 bg-gradient-to-r from-amber-950/90 via-amber-900/75 to-amber-950/90 border-b border-amber-500/50 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-amber-400/20 border border-amber-400/50 flex items-center justify-center shrink-0">
              <Zap className="w-5 h-5 text-amber-300 animate-pulse" />
            </div>
            <div>
              <div className="text-sm sm:text-base font-extrabold uppercase tracking-wide text-amber-200">
                Блиц-ивент: Калининградская область
              </div>
              <div className="flex items-center gap-1.5 text-xs text-amber-100/80">
                <EyeOff className="w-3.5 h-3.5 text-amber-300" />
                <span>
                  Обычные атаки приостановлены. Очки команд скрыты до окончания блица!
                </span>
              </div>
            </div>
          </div>

          <CountdownTimer
            endsAt={room?.timers?.kaliningrad_ends_at}
            serverTime={serverTime}
            serverOffsetMs={serverOffsetMs}
            label="Блиц"
            urgentThreshold={15}
            size="lg"
            className="!bg-amber-950/80 !border-amber-400/60 !text-amber-200"
          />
        </div>
      )}

      {/* Баннер итогов блица «Калининград» после kaliningrad:ended */}
      {kaliningradResult && !isKaliningradActive && (
        <div className="shrink-0 px-5 py-2.5 bg-slate-900/95 border-b border-amber-500/30 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 text-xs sm:text-sm">
            <Lock className="w-4 h-4 text-amber-400 shrink-0" />
            {kaliningradResult.winner_team_id != null ? (
              <span className="text-slate-200">
                Блиц «Калининград» выиграла команда{" "}
                <strong
                  style={{
                    color:
                      teamsMap[String(kaliningradResult.winner_team_id)]?.color ||
                      "#FBBF24",
                  }}
                >
                  {teamsMap[String(kaliningradResult.winner_team_id)]?.name ||
                    `#${kaliningradResult.winner_team_id}`}
                </strong>{" "}
                — регион закреплён навсегда!
              </span>
            ) : (
              <span className="text-slate-300">
                Блиц «Калининград» завершён без победителя — регион заблокирован до конца игры.
              </span>
            )}
          </div>

          {Array.isArray(kaliningradResult.scores) &&
            kaliningradResult.scores.length > 0 && (
              <div className="flex items-center gap-2 flex-wrap">
                {kaliningradResult.scores.map((s) => (
                  <span
                    key={s.team_id}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-xs tabular-nums"
                  >
                    <span
                      className="w-2 h-2 rounded-full"
                      style={{ backgroundColor: s.color || "#94A3B8" }}
                    />
                    <span className="text-slate-300">{s.name}:</span>
                    <strong className="text-white">{s.score}</strong>
                  </span>
                ))}
              </div>
            )}
        </div>
      )}

      {/* Основная рабочая область */}
      <main className="flex-1 min-h-0 p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Левая/центральная зона: крупная карта РФ */}
        <section className="lg:col-span-8 xl:col-span-9 min-h-[380px] lg:min-h-0 flex flex-col gap-3 relative">
          {/* Финальный баннер победителя над картой триколора */}
          {isFinished && winnerTeam && (
            <div className="shrink-0 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900/95 to-slate-900 border border-amber-400/40 px-5 py-3.5 flex flex-wrap items-center justify-between gap-4 shadow-xl">
              <div className="flex items-center gap-3.5">
                <div
                  className="w-11 h-11 rounded-xl flex items-center justify-center border border-white/20 shadow-lg shrink-0"
                  style={{ backgroundColor: winnerTeam.color || "#F59E0B" }}
                >
                  <Crown className="w-6 h-6 text-white" />
                </div>
                <div>
                  <div className="text-[11px] uppercase tracking-widest text-amber-300 font-semibold">
                    Победитель «Гонки за регионами»
                  </div>
                  <div className="text-xl sm:text-2xl font-extrabold text-white leading-tight">
                    Команда «{winnerTeam.name}»
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-5 tabular-nums">
                <div className="text-right">
                  <div className="text-2xl font-extrabold text-amber-300 leading-none">
                    {winnerTeam.regions_count ?? 0}
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1">
                    {pluralize(
                      winnerTeam.regions_count ?? 0,
                      "субъект РФ",
                      "субъекта РФ",
                      "субъектов РФ"
                    )}
                  </div>
                </div>
                <div className="h-8 w-px bg-slate-800" />
                <div className="text-right">
                  <div className="text-2xl font-extrabold text-white leading-none">
                    {Math.round((Number(winnerTeam.regions_percent) || 0) * 10) / 10}%
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1">
                    территории
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Контейнер карты */}
          <div className="flex-1 min-h-0 relative">
            <RussiaMap
              room={room}
              mode="projector"
              showTricolor={isFinished}
              className="w-full h-full"
            />

            {/* Карточка QR-кода в фазе лобби для быстрого подключения игроков */}
            {isLobby && (
              <div className="absolute bottom-4 left-4 z-20 rounded-2xl bg-slate-900/95 border border-slate-700/90 p-3.5 shadow-2xl backdrop-blur-md flex items-center gap-3.5 max-w-sm">
                <div className="p-2 rounded-xl bg-white shrink-0">
                  <QRCodeSVG value={joinUrl} size={88} level="M" />
                </div>
                <div className="min-w-0">
                  <div className="text-xs font-semibold uppercase tracking-wider text-sky-400">
                    Присоединиться к игре
                  </div>
                  <div className="text-xl font-mono font-extrabold text-white tracking-widest mt-0.5">
                    {normalizedCode}
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1 break-all">
                    {joinUrl}
                  </div>
                </div>
              </div>
            )}

            {/* Подпись финальной анимации триколора */}
            {isFinished && (
              <div className="pointer-events-none absolute bottom-4 left-1/2 -translate-x-1/2 z-20 px-4 py-1.5 rounded-full bg-slate-950/85 border border-slate-700/80 backdrop-blur-md flex items-center gap-2 text-xs text-slate-200 shadow-lg">
                <span className="inline-flex h-2.5 w-4 rounded-sm overflow-hidden border border-slate-600">
                  <span className="w-full h-full flex flex-col">
                    <span className="flex-1 bg-slate-50" />
                    <span className="flex-1 bg-[#0039A6]" />
                    <span className="flex-1 bg-[#D52B1E]" />
                  </span>
                </span>
                <span>Все 82 субъекта Российской Федерации</span>
              </div>
            )}
          </div>
        </section>

        {/* Правая колонка: двойной лидерборд и лента событий */}
        <aside className="lg:col-span-4 xl:col-span-3 min-h-0 flex flex-col gap-4">
          <DualLeaderboard
            teams={leaderboardTeams}
            compact
            title={isFinished ? "Итоговый зачёт" : "Лидерборд"}
            className={isFinished ? "flex-1 min-h-0" : "flex-[1.25] min-h-0"}
          />

          {!isFinished && (
            <EventFeed
              events={room?.events || []}
              teams={room?.teams || []}
              maxItems={25}
              className="flex-1 min-h-[200px] lg:min-h-0"
            />
          )}
        </aside>
      </main>
    </div>
  );
}
