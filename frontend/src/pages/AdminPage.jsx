import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { QRCodeSVG } from "qrcode.react";
import {
  Check,
  Copy,
  ExternalLink,
  Flag,
  Flame,
  Lock,
  LogOut,
  Monitor,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserX,
  Users,
} from "lucide-react";
import {
  adminLogin,
  createAdminRoom,
  deleteAdminRoom,
  finishGame,
  getAdminRoom,
  getAdminRooms,
  getStoredAdminToken,
  kickAdminPlayer,
  setStoredAdminToken,
  startGame,
  startKaliningrad,
  startSelection,
} from "../lib/api.js";
import { createRoomSocket } from "../lib/socket.js";

const STATUS_LABELS = {
  lobby: { label: "Лобби", cls: "bg-slate-800 text-slate-200 border-slate-700" },
  starting_selection: {
    label: "Выбор старта",
    cls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  playing: {
    label: "Идёт игра",
    cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
  finished: {
    label: "Завершена",
    cls: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  },
};

function formatCountdown(targetIso, offsetMs) {
  if (!targetIso) return null;
  const targetMs = Date.parse(targetIso);
  if (Number.isNaN(targetMs)) return null;
  const nowServerMs = Date.now() + offsetMs;
  const diffSec = Math.max(0, Math.ceil((targetMs - nowServerMs) / 1000));
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export default function AdminPage() {
  const [adminToken, setAdminToken] = useState(() => getStoredAdminToken());
  const [password, setPassword] = useState("");
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState("");

  const [rooms, setRooms] = useState([]);
  const [roomsLoading, setRoomsLoading] = useState(false);
  const [selectedCode, setSelectedCode] = useState("");
  const [roomSnapshot, setRoomSnapshot] = useState(null);
  const [serverOffsetMs, setServerOffsetMs] = useState(0);
  const [tick, setTick] = useState(0);

  // Create room form state
  const [teamCount, setTeamCount] = useState(4);
  const [maxPlayersPerTeam, setMaxPlayersPerTeam] = useState(5);
  const [scaleLength, setScaleLength] = useState(3);
  const [durationMinutes, setDurationMinutes] = useState(20);
  const [creating, setCreating] = useState(false);

  // Actions & feedback
  const [actionBusy, setActionBusy] = useState("");
  const [confirmFinish, setConfirmFinish] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmKickPlayerId, setConfirmKickPlayerId] = useState(null);
  const [bannerError, setBannerError] = useState("");
  const [bannerSuccess, setBannerSuccess] = useState("");
  const [copiedKey, setCopiedKey] = useState("");
  const [socketConnected, setSocketConnected] = useState(false);

  const socketRef = useRef(null);

  const syncServerTime = useCallback((serverTimeIso) => {
    if (!serverTimeIso) return;
    const parsed = Date.parse(serverTimeIso);
    if (!Number.isNaN(parsed)) {
      setServerOffsetMs(parsed - Date.now());
    }
  }, []);

  const handleLogout = useCallback(() => {
    setStoredAdminToken("");
    setAdminToken("");
    setRooms([]);
    setSelectedCode("");
    setRoomSnapshot(null);
    setBannerError("");
    setBannerSuccess("");
  }, []);

  const loadRooms = useCallback(
    async (tokenToUse) => {
      const tok = tokenToUse || adminToken;
      if (!tok) return;
      setRoomsLoading(true);
      try {
        const res = await getAdminRooms(tok);
        const list = res?.rooms || [];
        setRooms(list);
        setSelectedCode((prev) => {
          if (prev && list.some((r) => r.code === prev)) return prev;
          return list[0]?.code || "";
        });
      } catch (err) {
        if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
          handleLogout();
          setAuthError("Сессия администратора истекла. Войдите снова.");
        } else {
          setBannerError(err?.message || "Не удалось загрузить список комнат");
        }
      } finally {
        setRoomsLoading(false);
      }
    },
    [adminToken, handleLogout]
  );

  const loadSelectedRoom = useCallback(
    async (code, tokenToUse) => {
      const tok = tokenToUse || adminToken;
      if (!tok || !code) return;
      try {
        const res = await getAdminRoom(tok, code);
        if (res?.room) {
          setRoomSnapshot(res.room);
          syncServerTime(res.room.server_time);
        }
      } catch (err) {
        if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
          handleLogout();
        } else {
          setBannerError(err?.message || "Не удалось загрузить состояние комнаты");
        }
      }
    },
    [adminToken, handleLogout, syncServerTime]
  );

  useEffect(() => {
    if (adminToken) {
      loadRooms(adminToken);
    }
  }, [adminToken, loadRooms]);

  useEffect(() => {
    if (!adminToken || !selectedCode) {
      setRoomSnapshot(null);
      return;
    }
    setConfirmFinish(false);
    setConfirmDelete(false);
    setConfirmKickPlayerId(null);
    loadSelectedRoom(selectedCode, adminToken);
  }, [adminToken, selectedCode, loadSelectedRoom]);

  // Live Socket.IO connection for selected room
  useEffect(() => {
    if (!adminToken || !selectedCode) {
      setSocketConnected(false);
      return undefined;
    }

    const socket = createRoomSocket({
      roomCode: selectedCode,
      role: "admin",
      adminToken,
    });
    socketRef.current = socket;

    socket.on("connect", () => setSocketConnected(true));
    socket.on("disconnect", () => setSocketConnected(false));

    socket.on("room:state", (snapshot) => {
      if (!snapshot || snapshot.code !== selectedCode) return;
      setRoomSnapshot(snapshot);
      syncServerTime(snapshot.server_time);
      setRooms((prev) =>
        prev.map((item) =>
          item.code === snapshot.code
            ? {
                ...item,
                status: snapshot.status,
                players_count:
                  (snapshot.teams || []).reduce((acc, t) => acc + (t.players?.length || 0), 0) +
                  (snapshot.unassigned_players?.length || 0),
              }
            : item
        )
      );
    });

    socket.on("selection:voting_opened", (payload) => {
      syncServerTime(payload?.server_time);
      setRoomSnapshot((prev) =>
        prev
          ? {
              ...prev,
              selection: {
                ...(prev.selection || {}),
                voting_open: Boolean(payload?.voting_open ?? true),
              },
            }
          : prev
      );
    });

    socket.on("selection:updated", (payload) => {
      setRoomSnapshot((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          selection: {
            ...(prev.selection || {}),
            votes_by_team: payload?.votes_by_team ?? prev.selection?.votes_by_team,
            blocked_region_ids: payload?.blocked_region_ids ?? prev.selection?.blocked_region_ids,
          },
          regions: payload?.regions ? { ...prev.regions, ...payload.regions } : prev.regions,
          teams: payload?.teams ?? prev.teams,
          events: payload?.event
            ? [payload.event, ...(prev.events || [])].slice(0, 50)
            : prev.events,
        };
      });
    });

    socket.on("region:updated", (payload) => {
      setRoomSnapshot((prev) => {
        if (!prev) return prev;
        const nextRegions = { ...(prev.regions || {}) };
        if (payload?.region_id && payload?.region) {
          nextRegions[payload.region_id] = payload.region;
        }
        return {
          ...prev,
          regions: nextRegions,
          teams: payload?.teams ?? prev.teams,
          events: payload?.event
            ? [payload.event, ...(prev.events || [])].slice(0, 50)
            : prev.events,
        };
      });
    });

    socket.on("kaliningrad:started", (payload) => {
      syncServerTime(payload?.server_time);
      setRoomSnapshot((prev) =>
        prev
          ? {
              ...prev,
              timers: {
                ...(prev.timers || {}),
                kaliningrad_status: "active",
                kaliningrad_ends_at: payload?.ends_at || null,
              },
            }
          : prev
      );
    });

    socket.on("kaliningrad:ended", (payload) => {
      setRoomSnapshot((prev) => {
        if (!prev) return prev;
        const nextRegions = { ...(prev.regions || {}) };
        if (payload?.region) {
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
          teams: payload?.teams ?? prev.teams,
          kaliningrad_result: {
            winner_team_id: payload?.winner_team_id ?? null,
            scores: payload?.scores || [],
          },
          events: payload?.event
            ? [payload.event, ...(prev.events || [])].slice(0, 50)
            : prev.events,
        };
      });
    });

    socket.on("game:finished", (payload) => {
      if (payload?.room) {
        setRoomSnapshot(payload.room);
        syncServerTime(payload.room.server_time);
      }
      setConfirmFinish(false);
    });

    socket.on("room:error", (err) => {
      if (err?.message) {
        setBannerError(err.message);
      }
    });

    return () => {
      socket.disconnect();
      socketRef.current = null;
      setSocketConnected(false);
    };
  }, [adminToken, selectedCode, syncServerTime]);

  // 1-second timer tick for countdown display
  useEffect(() => {
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, []);

  const handleLoginSubmit = async (e) => {
    e.preventDefault();
    if (!password.trim()) {
      setAuthError("Введите пароль администратора");
      return;
    }
    setAuthError("");
    setAuthLoading(true);
    try {
      const res = await adminLogin(password);
      const token = res?.token;
      if (!token) {
        throw new Error("Сервер не вернул токен");
      }
      setStoredAdminToken(token);
      setAdminToken(token);
      setPassword("");
    } catch (err) {
      setAuthError(err?.message || "Неверный пароль");
    } finally {
      setAuthLoading(false);
    }
  };

  const handleCreateRoom = async (e) => {
    e.preventDefault();
    setBannerError("");
    setBannerSuccess("");
    setCreating(true);
    try {
      const res = await createAdminRoom(adminToken, {
        team_count: Number(teamCount),
        max_players_per_team: Number(maxPlayersPerTeam),
        scale_length: Number(scaleLength),
        duration_minutes: Number(durationMinutes),
      });
      if (res?.room) {
        setRoomSnapshot(res.room);
        setSelectedCode(res.room.code);
        syncServerTime(res.room.server_time);
        setBannerSuccess(`Комната ${res.room.code} создана`);
      }
      await loadRooms(adminToken);
    } catch (err) {
      if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
        handleLogout();
      } else {
        setBannerError(err?.message || "Не удалось создать комнату");
      }
    } finally {
      setCreating(false);
    }
  };

  const runPhaseAction = async (key, fn, successText) => {
    if (!selectedCode || !adminToken) return;
    setBannerError("");
    setBannerSuccess("");
    setActionBusy(key);
    try {
      const res = await fn(adminToken, selectedCode);
      if (res?.room) {
        setRoomSnapshot(res.room);
        syncServerTime(res.room.server_time);
      }
      setBannerSuccess(successText);
      setConfirmFinish(false);
    } catch (err) {
      if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
        handleLogout();
      } else {
        setBannerError(err?.message || "Не удалось выполнить действие");
      }
    } finally {
      setActionBusy("");
    }
  };

  const handleDeleteRoom = async () => {
    if (!selectedCode || !adminToken) return;
    const codeToDelete = selectedCode;
    setBannerError("");
    setBannerSuccess("");
    setActionBusy("delete");
    try {
      await deleteAdminRoom(adminToken, codeToDelete);
      setConfirmDelete(false);
      setConfirmFinish(false);
      setRoomSnapshot(null);
      setRooms((prev) => {
        const remaining = prev.filter((item) => item.code !== codeToDelete);
        setSelectedCode(remaining[0]?.code || "");
        return remaining;
      });
      setBannerSuccess(`Комната ${codeToDelete} удалена.`);
    } catch (err) {
      if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
        handleLogout();
      } else {
        setBannerError(err?.message || "Не удалось удалить комнату");
      }
    } finally {
      setActionBusy("");
    }
  };

  const handleKickPlayer = async (playerObj) => {
    if (!selectedCode || !adminToken || !playerObj?.id) return;
    setBannerError("");
    setBannerSuccess("");
    setActionBusy(`kick-${playerObj.id}`);
    try {
      const res = await kickAdminPlayer(adminToken, selectedCode, playerObj.id);
      if (res?.room) {
        setRoomSnapshot(res.room);
        syncServerTime(res.room.server_time);
      }
      setConfirmKickPlayerId(null);
      setBannerSuccess(`Игрок ${playerObj.first_name} ${playerObj.last_name} исключён из комнаты.`);
    } catch (err) {
      if (err?.status === 401 || err?.code === "UNAUTHORIZED") {
        handleLogout();
      } else {
        setBannerError(err?.message || "Не удалось исключить игрока");
      }
    } finally {
      setActionBusy("");
    }
  };

  const copyText = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((prev) => (prev === key ? "" : prev)), 1800);
    } catch {
      setBannerError("Не удалось скопировать в буфер обмена");
    }
  };

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const joinUrl = selectedCode ? `${origin}/room/${selectedCode}` : "";
  const projectorUrl = selectedCode ? `${origin}/projector/${selectedCode}` : "";

  const totalPlayers = useMemo(() => {
    if (!roomSnapshot) return 0;
    const inTeams = (roomSnapshot.teams || []).reduce(
      (sum, t) => sum + (t.players?.length || 0),
      0
    );
    return inTeams + (roomSnapshot.unassigned_players?.length || 0);
  }, [roomSnapshot]);

  // Force recompute countdown on tick
  const activeTimer = useMemo(() => {
    void tick;
    if (!roomSnapshot?.timers) return null;
    if (
      roomSnapshot.status === "playing" &&
      roomSnapshot.timers.kaliningrad_status === "active" &&
      roomSnapshot.timers.kaliningrad_ends_at
    ) {
      return {
        label: "Блиц «Калининград»",
        value: formatCountdown(roomSnapshot.timers.kaliningrad_ends_at, serverOffsetMs),
        tone: "text-amber-300",
      };
    }
    if (
      roomSnapshot.status === "starting_selection" &&
      roomSnapshot.timers.selection_discussion_ends_at &&
      !roomSnapshot.selection?.voting_open
    ) {
      return {
        label: "Обсуждение старта",
        value: formatCountdown(roomSnapshot.timers.selection_discussion_ends_at, serverOffsetMs),
        tone: "text-amber-300",
      };
    }
    if (roomSnapshot.status === "playing" && roomSnapshot.timers.game_ends_at) {
      return {
        label: "До конца игры",
        value: formatCountdown(roomSnapshot.timers.game_ends_at, serverOffsetMs),
        tone: "text-emerald-300",
      };
    }
    return null;
  }, [roomSnapshot, serverOffsetMs, tick]);

  if (!adminToken) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center p-4">
        <div className="w-full max-w-sm bg-slate-900 border border-slate-800 rounded-2xl p-6 shadow-2xl">
          <div className="flex items-center gap-3 mb-5">
            <div className="w-10 h-10 rounded-xl bg-sky-500/15 border border-sky-500/30 flex items-center justify-center text-sky-400">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold text-white">Админ-панель</h1>
              <p className="text-xs text-slate-400">Вход для ведущего игры</p>
            </div>
          </div>

          <form onSubmit={handleLoginSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="admin-password"
                className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-1.5"
              >
                Пароль администратора
              </label>
              <div className="relative">
                <Lock className="w-4 h-4 text-slate-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
                <input
                  id="admin-password"
                  type="password"
                  autoFocus
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (authError) setAuthError("");
                  }}
                  placeholder="Введите ADMIN_PASSWORD"
                  className="w-full rounded-xl bg-slate-950 border border-slate-700 pl-10 pr-4 py-3 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-sky-500"
                />
              </div>
            </div>

            {authError && (
              <div className="rounded-xl bg-red-500/10 border border-red-500/30 px-3 py-2 text-xs text-red-300">
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={authLoading}
              className="w-full rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 font-bold py-3 text-sm transition"
            >
              {authLoading ? "Вход..." : "Войти"}
            </button>
          </form>

          <div className="mt-5 pt-4 border-t border-slate-800 text-center">
            <Link to="/" className="text-xs text-slate-400 hover:text-slate-200 transition">
              ← Вернуться на главную
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const status = roomSnapshot?.status;
  const kaliningradStatus = roomSnapshot?.timers?.kaliningrad_status || "idle";
  const statusBadge = STATUS_LABELS[status] || STATUS_LABELS.lobby;

  const canStartSelection = status === "lobby";
  const canStartGame = status === "starting_selection";
  const canStartKaliningrad = status === "playing" && kaliningradStatus === "idle";
  const canFinishGame = status === "starting_selection" || status === "playing";

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 bg-slate-950/90 backdrop-blur border-b border-slate-800">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <Link
              to="/"
              className="w-9 h-9 rounded-xl bg-sky-500/15 border border-sky-500/30 flex items-center justify-center text-sky-400 shrink-0"
              title="На главную"
            >
              <ShieldCheck className="w-5 h-5" />
            </Link>
            <div className="min-w-0">
              <h1 className="text-base sm:text-lg font-bold text-white truncate">
                Панель ведущего — Гонка за регионами
              </h1>
              <p className="text-xs text-slate-400 hidden sm:block">
                Создание комнат, QR-код, проектор и управление фазами игры
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {selectedCode && (
              <span
                className={`hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border ${
                  socketConnected
                    ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                    : "bg-slate-800 border-slate-700 text-slate-400"
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${
                    socketConnected ? "bg-emerald-400" : "bg-slate-500"
                  }`}
                />
                {socketConnected ? "Live" : "Оффлайн"}
              </span>
            )}
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-800 text-xs font-medium text-slate-300 transition"
            >
              <LogOut className="w-4 h-4" />
              <span>Выйти</span>
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 py-6 space-y-6">
        {bannerError && (
          <div className="rounded-xl bg-red-500/10 border border-red-500/30 px-4 py-3 text-sm text-red-300 flex items-center justify-between gap-3">
            <span>{bannerError}</span>
            <button
              type="button"
              onClick={() => setBannerError("")}
              className="text-xs text-red-200 hover:underline shrink-0"
            >
              Скрыть
            </button>
          </div>
        )}

        {bannerSuccess && (
          <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 px-4 py-3 text-sm text-emerald-300 flex items-center justify-between gap-3">
            <span>{bannerSuccess}</span>
            <button
              type="button"
              onClick={() => setBannerSuccess("")}
              className="text-xs text-emerald-200 hover:underline shrink-0"
            >
              Скрыть
            </button>
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Left column: Create room + Rooms list */}
          <div className="lg:col-span-4 space-y-6">
            <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5">
              <div className="flex items-center gap-2 mb-4">
                <Plus className="w-5 h-5 text-sky-400" />
                <h2 className="text-base font-bold text-white">Создать комнату</h2>
              </div>

              <form onSubmit={handleCreateRoom} className="space-y-3.5">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">
                      Команд (N)
                    </label>
                    <input
                      type="number"
                      min={2}
                      max={12}
                      required
                      value={teamCount}
                      onChange={(e) => setTeamCount(e.target.value)}
                      className="w-full rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">
                      Лимит игроков
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={50}
                      required
                      value={maxPlayersPerTeam}
                      onChange={(e) => setMaxPlayersPerTeam(e.target.value)}
                      className="w-full rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">
                      Шкала контроля (L)
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      required
                      value={scaleLength}
                      onChange={(e) => setScaleLength(e.target.value)}
                      className="w-full rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">
                      Длительность (мин)
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={180}
                      required
                      value={durationMinutes}
                      onChange={(e) => setDurationMinutes(e.target.value)}
                      className="w-full rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:ring-2 focus:ring-sky-500"
                    />
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={creating}
                  className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 font-bold py-2.5 text-sm transition"
                >
                  <Plus className="w-4 h-4" />
                  <span>{creating ? "Создание..." : "Создать игровую комнату"}</span>
                </button>
              </form>
            </section>

            <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-base font-bold text-white">Комнаты</h2>
                <button
                  type="button"
                  onClick={() => loadRooms(adminToken)}
                  disabled={roomsLoading}
                  className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-white transition"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${roomsLoading ? "animate-spin" : ""}`} />
                  <span>Обновить</span>
                </button>
              </div>

              {rooms.length === 0 ? (
                <p className="text-sm text-slate-500 py-4 text-center">
                  Комнат пока нет. Создайте первую комнату выше.
                </p>
              ) : (
                <div className="space-y-2 max-h-[360px] overflow-y-auto pr-1">
                  {rooms.map((r) => {
                    const isSelected = r.code === selectedCode;
                    const badge = STATUS_LABELS[r.status] || STATUS_LABELS.lobby;
                    return (
                      <button
                        key={r.code}
                        type="button"
                        onClick={() => setSelectedCode(r.code)}
                        className={`w-full text-left rounded-xl p-3 border transition ${
                          isSelected
                            ? "bg-sky-500/10 border-sky-500/50"
                            : "bg-slate-950/60 border-slate-800 hover:border-slate-700"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono font-bold text-white tracking-wider">
                            {r.code}
                          </span>
                          <span
                            className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${badge.cls}`}
                          >
                            {badge.label}
                          </span>
                        </div>
                        <div className="mt-1.5 flex items-center gap-3 text-xs text-slate-400">
                          <span>{r.team_count} ком.</span>
                          <span>L={r.scale_length}</span>
                          <span>{Math.round((r.duration_seconds || 1200) / 60)} мин</span>
                          <span className="ml-auto inline-flex items-center gap-1">
                            <Users className="w-3.5 h-3.5" />
                            {r.players_count ?? 0}
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </section>
          </div>

          {/* Right column: Selected room management */}
          <div className="lg:col-span-8 space-y-6">
            {!roomSnapshot ? (
              <div className="bg-slate-900 border border-slate-800 rounded-2xl p-10 text-center text-slate-400">
                Выберите комнату слева или создайте новую, чтобы открыть пульт управления.
              </div>
            ) : (
              <>
                {/* Room header + Links + QR */}
                <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 sm:p-6">
                  <div className="flex flex-wrap items-start justify-between gap-4 pb-5 border-b border-slate-800">
                    <div>
                      <div className="flex items-center gap-3 flex-wrap">
                        <span className="text-2xl sm:text-3xl font-mono font-extrabold tracking-widest text-white">
                          {roomSnapshot.code}
                        </span>
                        <span
                          className={`text-xs font-semibold px-3 py-1 rounded-full border ${statusBadge.cls}`}
                        >
                          {statusBadge.label}
                        </span>
                        {kaliningradStatus === "active" && (
                          <span className="text-xs font-semibold px-3 py-1 rounded-full border bg-amber-500/20 border-amber-400/40 text-amber-200 animate-pulse">
                            Ивент: Калининград
                          </span>
                        )}
                      </div>
                      <p className="mt-1.5 text-xs text-slate-400">
                        Команд: {roomSnapshot.config?.team_count} · Лимит:{" "}
                        {roomSnapshot.config?.max_players_per_team} · Шкала L=
                        {roomSnapshot.config?.scale_length} · Длительность:{" "}
                        {Math.round((roomSnapshot.config?.duration_seconds || 1200) / 60)} мин ·
                        Игроков: {totalPlayers}
                      </p>
                    </div>

                    {activeTimer?.value && (
                      <div className="rounded-xl bg-slate-950 border border-slate-800 px-4 py-2 text-right">
                        <div className="text-[11px] uppercase tracking-wider text-slate-400">
                          {activeTimer.label}
                        </div>
                        <div className={`text-2xl font-mono font-bold ${activeTimer.tone}`}>
                          {activeTimer.value}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="mt-5 grid grid-cols-1 md:grid-cols-12 gap-5 items-center">
                    <div className="md:col-span-4 flex flex-col items-center justify-center bg-white rounded-2xl p-4">
                      <QRCodeSVG value={joinUrl} size={168} level="M" includeMargin={false} />
                      <span className="mt-2 text-[11px] font-semibold text-slate-700">
                        QR-код для игроков
                      </span>
                    </div>

                    <div className="md:col-span-8 space-y-4">
                      <div>
                        <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-1.5">
                          Ссылка для игроков
                        </label>
                        <div className="flex items-center gap-2">
                          <input
                            type="text"
                            readOnly
                            value={joinUrl}
                            className="flex-1 rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-xs sm:text-sm font-mono text-slate-200"
                          />
                          <button
                            type="button"
                            onClick={() => copyText("join", joinUrl)}
                            className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-white transition shrink-0"
                          >
                            {copiedKey === "join" ? (
                              <Check className="w-4 h-4 text-emerald-400" />
                            ) : (
                              <Copy className="w-4 h-4" />
                            )}
                            <span>{copiedKey === "join" ? "Скопировано" : "Копировать"}</span>
                          </button>
                        </div>
                      </div>

                      <div>
                        <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-1.5">
                          Экран проектора
                        </label>
                        <div className="flex items-center gap-2">
                          <input
                            type="text"
                            readOnly
                            value={projectorUrl}
                            className="flex-1 rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-xs sm:text-sm font-mono text-slate-200"
                          />
                          <button
                            type="button"
                            onClick={() => copyText("projector", projectorUrl)}
                            className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-white transition shrink-0"
                            title="Копировать ссылку проектора"
                          >
                            {copiedKey === "projector" ? (
                              <Check className="w-4 h-4 text-emerald-400" />
                            ) : (
                              <Copy className="w-4 h-4" />
                            )}
                          </button>
                          <a
                            href={`/projector/${encodeURIComponent(roomSnapshot.code)}`}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-xl bg-sky-500/15 hover:bg-sky-500/25 border border-sky-500/30 text-xs font-semibold text-sky-300 transition shrink-0"
                          >
                            <Monitor className="w-4 h-4" />
                            <span>Открыть</span>
                            <ExternalLink className="w-3.5 h-3.5" />
                          </a>
                        </div>
                      </div>
                    </div>
                  </div>
                </section>

                {/* Phase controls */}
                <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 sm:p-6">
                  <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                    <h2 className="text-base font-bold text-white">Управление фазами игры</h2>
                    <div className="flex items-center gap-3">
                      <button
                        type="button"
                        onClick={() => loadSelectedRoom(roomSnapshot.code, adminToken)}
                        className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-white transition"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        <span>Синхронизировать</span>
                      </button>

                      {!confirmDelete ? (
                        <button
                          type="button"
                          disabled={Boolean(actionBusy)}
                          onClick={() => setConfirmDelete(true)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-red-500/10 hover:bg-red-500/20 border border-red-500/30 disabled:opacity-50 text-xs font-semibold text-red-300 transition"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          <span>Удалить комнату</span>
                        </button>
                      ) : (
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={Boolean(actionBusy)}
                            onClick={handleDeleteRoom}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 disabled:opacity-60 text-xs font-bold text-white transition"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                            <span>
                              {actionBusy === "delete" ? "Удаление..." : "Подтвердить удаление"}
                            </span>
                          </button>
                          <button
                            type="button"
                            disabled={Boolean(actionBusy)}
                            onClick={() => setConfirmDelete(false)}
                            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 transition"
                          >
                            Отмена
                          </button>
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <button
                      type="button"
                      disabled={!canStartSelection || Boolean(actionBusy)}
                      onClick={() =>
                        runPhaseAction(
                          "selection",
                          startSelection,
                          "Запущена фаза выбора стартовых регионов (20с обсуждения)"
                        )
                      }
                      className="flex items-center justify-center gap-2 rounded-xl px-4 py-3.5 text-sm font-bold bg-amber-500 hover:bg-amber-400 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-slate-950 transition"
                    >
                      <Sparkles className="w-4 h-4 shrink-0" />
                      <span>
                        {actionBusy === "selection"
                          ? "Запуск..."
                          : "Запустить выбор стартовых регионов"}
                      </span>
                    </button>

                    <button
                      type="button"
                      disabled={!canStartGame || Boolean(actionBusy)}
                      onClick={() =>
                        runPhaseAction(
                          "start",
                          startGame,
                          "Игра запущена! Основной таймер активирован."
                        )
                      }
                      className="flex items-center justify-center gap-2 rounded-xl px-4 py-3.5 text-sm font-bold bg-emerald-500 hover:bg-emerald-400 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-slate-950 transition"
                    >
                      <Play className="w-4 h-4 shrink-0" />
                      <span>{actionBusy === "start" ? "Запуск..." : "Старт игры"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={!canStartKaliningrad || Boolean(actionBusy)}
                      onClick={() =>
                        runPhaseAction(
                          "kaliningrad",
                          startKaliningrad,
                          "Запущен 60-секундный блиц «Калининград»!"
                        )
                      }
                      className="flex items-center justify-center gap-2 rounded-xl px-4 py-3.5 text-sm font-bold bg-violet-500 hover:bg-violet-400 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-white transition"
                    >
                      <Flame className="w-4 h-4 shrink-0" />
                      <span>
                        {actionBusy === "kaliningrad"
                          ? "Запуск..."
                          : kaliningradStatus === "active"
                          ? "Ивент «Калининград» уже идёт"
                          : kaliningradStatus === "finished"
                          ? "Ивент «Калининград» завершён"
                          : "Запустить ивент: Калининград"}
                      </span>
                    </button>

                    {!confirmFinish ? (
                      <button
                        type="button"
                        disabled={!canFinishGame || Boolean(actionBusy)}
                        onClick={() => setConfirmFinish(true)}
                        className="flex items-center justify-center gap-2 rounded-xl px-4 py-3.5 text-sm font-bold bg-red-500/15 hover:bg-red-500/25 border border-red-500/40 disabled:bg-slate-800 disabled:border-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-red-300 transition"
                      >
                        <Flag className="w-4 h-4 shrink-0" />
                        <span>Завершить игру досрочно</span>
                      </button>
                    ) : (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={Boolean(actionBusy)}
                          onClick={() =>
                            runPhaseAction("finish", finishGame, "Игра завершена досрочно.")
                          }
                          className="flex-1 rounded-xl px-3 py-3.5 text-sm font-bold bg-red-600 hover:bg-red-500 text-white transition"
                        >
                          {actionBusy === "finish" ? "Завершение..." : "Подтвердить завершение"}
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmFinish(false)}
                          className="rounded-xl px-3 py-3.5 text-sm font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 transition"
                        >
                          Отмена
                        </button>
                      </div>
                    )}
                  </div>
                </section>

                {/* Teams summary */}
                <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 sm:p-6">
                  <div className="flex items-center justify-between mb-4">
                    <h2 className="text-base font-bold text-white">
                      Команды ({roomSnapshot.teams?.length || 0})
                    </h2>
                    <span className="text-xs text-slate-400">
                      Без команды: {roomSnapshot.unassigned_players?.length || 0}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {(roomSnapshot.teams || []).map((team) => (
                      <div
                        key={team.id}
                        className={`rounded-xl border p-3.5 bg-slate-950/60 ${
                          team.is_eliminated ? "border-slate-800 opacity-55" : "border-slate-800"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="w-3.5 h-3.5 rounded-full shrink-0"
                              style={{ backgroundColor: team.color }}
                            />
                            <span className="font-bold text-sm text-white truncate">
                              {team.name}
                            </span>
                            {team.is_eliminated && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                                выбыла
                              </span>
                            )}
                          </div>
                          <span className="text-xs text-slate-400 shrink-0">
                            {team.players?.length || 0}/{roomSnapshot.config?.max_players_per_team}{" "}
                            · {team.regions_count ?? 0} рег.
                          </span>
                        </div>

                        {team.players?.length > 0 ? (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {team.players.map((p) => {
                              const isConfirming = confirmKickPlayerId === p.id;
                              const isKicking = actionBusy === `kick-${p.id}`;
                              return (
                                <span
                                  key={p.id}
                                  title="Правильных ответов"
                                  className="inline-flex items-center gap-1.5 text-xs bg-slate-900 border border-slate-800 rounded-lg px-2 py-1 text-slate-300"
                                >
                                  <span>
                                    {p.first_name} {p.last_name}
                                    {p.correct_answers > 0 ? ` (${p.correct_answers} верн.)` : ""}
                                  </span>
                                  {!isConfirming ? (
                                    <button
                                      type="button"
                                      disabled={Boolean(actionBusy)}
                                      onClick={() => setConfirmKickPlayerId(p.id)}
                                      title="Кикнуть игрока"
                                      className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-red-500/10 hover:bg-red-500/25 border border-red-500/30 text-[10px] font-semibold text-red-300 disabled:opacity-50 transition"
                                    >
                                      <UserX className="w-3 h-3" />
                                      <span>Кикнуть</span>
                                    </button>
                                  ) : (
                                    <span className="inline-flex items-center gap-1">
                                      <button
                                        type="button"
                                        disabled={Boolean(actionBusy)}
                                        onClick={() => handleKickPlayer(p)}
                                        className="px-1.5 py-0.5 rounded bg-red-600 hover:bg-red-500 text-[10px] font-bold text-white transition"
                                      >
                                        {isKicking ? "..." : "Да"}
                                      </button>
                                      <button
                                        type="button"
                                        disabled={Boolean(actionBusy)}
                                        onClick={() => setConfirmKickPlayerId(null)}
                                        className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-[10px] text-slate-200 transition"
                                      >
                                        Нет
                                      </button>
                                    </span>
                                  )}
                                </span>
                              );
                            })}
                          </div>
                        ) : (
                          <p className="mt-2 text-xs text-slate-500">Нет участников</p>
                        )}
                      </div>
                    ))}
                  </div>

                  {roomSnapshot.unassigned_players?.length > 0 && (
                    <div className="mt-4 pt-4 border-t border-slate-800">
                      <div className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">
                        Без команды ({roomSnapshot.unassigned_players.length})
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {roomSnapshot.unassigned_players.map((p) => {
                          const isConfirming = confirmKickPlayerId === p.id;
                          const isKicking = actionBusy === `kick-${p.id}`;
                          return (
                            <span
                              key={p.id}
                              className="inline-flex items-center gap-1.5 text-xs bg-slate-950 border border-slate-800 rounded-lg px-2 py-1 text-slate-300"
                            >
                              <span>
                                {p.first_name} {p.last_name}
                              </span>
                              {!isConfirming ? (
                                <button
                                  type="button"
                                  disabled={Boolean(actionBusy)}
                                  onClick={() => setConfirmKickPlayerId(p.id)}
                                  title="Кикнуть игрока"
                                  className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-red-500/10 hover:bg-red-500/25 border border-red-500/30 text-[10px] font-semibold text-red-300 disabled:opacity-50 transition"
                                >
                                  <UserX className="w-3 h-3" />
                                  <span>Кикнуть</span>
                                </button>
                              ) : (
                                <span className="inline-flex items-center gap-1">
                                  <button
                                    type="button"
                                    disabled={Boolean(actionBusy)}
                                    onClick={() => handleKickPlayer(p)}
                                    className="px-1.5 py-0.5 rounded bg-red-600 hover:bg-red-500 text-[10px] font-bold text-white transition"
                                  >
                                    {isKicking ? "..." : "Да"}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={Boolean(actionBusy)}
                                    onClick={() => setConfirmKickPlayerId(null)}
                                    className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-[10px] text-slate-200 transition"
                                  >
                                    Нет
                                  </button>
                                </span>
                              )}
                            </span>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </section>
              </>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
