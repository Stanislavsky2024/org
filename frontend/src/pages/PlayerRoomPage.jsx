import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Flame,
  HelpCircle,
  Lock,
  LogOut,
  MapPin,
  ShieldAlert,
  Swords,
  Trophy,
  UserPlus,
  Users,
  Wifi,
  WifiOff,
} from "lucide-react";
import {
  getMe,
  getRegions,
  getRoom,
  getStoredPlayerToken,
  joinRoom,
  setStoredPlayerToken,
} from "../lib/api.js";
import { createRoomSocket } from "../lib/socket.js";
import {
  computeServerOffsetMs,
  formatPercent,
  formatPlayerName,
  getRemainingSeconds,
  pluralize,
  STATUS_LABELS,
} from "../lib/format.js";
import RussiaMap from "../components/RussiaMap.jsx";
import CountdownTimer from "../components/CountdownTimer.jsx";
import DualLeaderboard from "../components/DualLeaderboard.jsx";
import QuestionModal from "../components/QuestionModal.jsx";
import KaliningradModal from "../components/KaliningradModal.jsx";
import HelpModal from "../components/HelpModal.jsx";

function prependUniqueEvent(prevEvents, newEvent) {
  if (!newEvent) return prevEvents || [];
  const list = Array.isArray(prevEvents) ? prevEvents : [];
  if (newEvent.id != null && list.some((e) => e.id === newEvent.id)) {
    return list;
  }
  return [newEvent, ...list].slice(0, 40);
}

export default function PlayerRoomPage() {
  const { roomCode } = useParams();
  const normalizedCode = String(roomCode || "").trim().toUpperCase();

  // Auth / session state
  const [playerToken, setPlayerToken] = useState(() => getStoredPlayerToken(normalizedCode));
  const [player, setPlayer] = useState(null);
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState("");

  // Registration form
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState("");

  // Room & map reference data
  const [room, setRoom] = useState(null);
  const [regionsList, setRegionsList] = useState([]);
  const [finalLeaderboard, setFinalLeaderboard] = useState(null);
  const [socketConnected, setSocketConnected] = useState(false);
  const [serverOffsetMs, setServerOffsetMs] = useState(0);

  // Modals, quiz & persistent cooldown state
  const [activeQuestion, setActiveQuestion] = useState(null);
  const [heldRegionQuestion, setHeldRegionQuestion] = useState(null);
  const [questionSubmitting, setQuestionSubmitting] = useState(false);

  const [kaliningradOpen, setKaliningradOpen] = useState(false);
  const [kaliningradQuestion, setKaliningradQuestion] = useState(null);
  const [heldKgdQuestion, setHeldKgdQuestion] = useState(null);
  const [kaliningradScore, setKaliningradScore] = useState(0);
  const [kaliningradSubmitting, setKaliningradSubmitting] = useState(false);

  const [cooldownUntil, setCooldownUntil] = useState(null);
  const [cooldownDuration, setCooldownDuration] = useState(null);
  const [cooldownReason, setCooldownReason] = useState(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [kickedNotice, setKickedNotice] = useState("");
  const [pendingForfeitAttemptId, setPendingForfeitAttemptId] = useState(null);

  // Toast notifications
  const [toast, setToast] = useState(null);
  const toastTimerRef = useRef(null);
  const socketRef = useRef(null);
  const myTeamRef = useRef(null);
  const activeQuestionRef = useRef(null);
  const kaliningradQuestionRef = useRef(null);
  const pendingForfeitRef = useRef(null);

  const clearPendingForfeit = useCallback(() => {
    pendingForfeitRef.current = null;
    setPendingForfeitAttemptId(null);
  }, []);

  const emitForfeitQuestion = useCallback(
    (attemptId, questionId) => {
      if (!attemptId || !socketRef.current) return;
      socketRef.current.emit("forfeit_question", {
        attempt_id: attemptId,
        question_id: questionId ?? null,
        room_code: normalizedCode,
        reason: "left_page",
      });
    },
    [normalizedCode]
  );

  const syncServerTime = useCallback((serverTimeIso) => {
    if (!serverTimeIso) return;
    const parsed = Date.parse(serverTimeIso);
    if (!Number.isNaN(parsed)) {
      setServerOffsetMs(computeServerOffsetMs(serverTimeIso));
    }
  }, []);

  const applyCooldown = useCallback((untilIso, reason = null, durationSeconds = null) => {
    if (!untilIso) return;
    const nextMs = Date.parse(untilIso);
    if (Number.isNaN(nextMs)) return;
    setCooldownUntil((prev) => {
      const prevMs = prev ? Date.parse(prev) : NaN;
      if (!Number.isNaN(prevMs) && prevMs >= nextMs) {
        return prev;
      }
      return untilIso;
    });
    if (typeof durationSeconds === "number" && durationSeconds > 0) {
      setCooldownDuration((prev) =>
        prev != null && prev > durationSeconds ? prev : durationSeconds
      );
    }
    if (reason) {
      setCooldownReason(reason);
    }
  }, []);

  const handleCooldownEnd = useCallback(() => {
    setHeldRegionQuestion(null);
    setHeldKgdQuestion(null);
    setCooldownDuration(null);
    setCooldownReason(null);
  }, []);

  const showToast = useCallback((message, tone = "info", durationMs = 3500) => {
    if (!message) return;
    setToast({ message, tone });
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null);
    }, durationMs);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  // Load regions catalog for neighbor highlighting
  useEffect(() => {
    let cancelled = false;
    getRegions()
      .then((res) => {
        if (!cancelled && Array.isArray(res?.regions)) {
          setRegionsList(res.regions);
        }
      })
      .catch(() => {
        // Fallback to russiaMapData inside RussiaMap
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Bootstrap: restore session via GET /api/rooms/:code/me or load public room snapshot
  useEffect(() => {
    let cancelled = false;
    const storedToken = getStoredPlayerToken(normalizedCode);
    setPlayerToken(storedToken);
    setBootLoading(true);
    setBootError("");

    async function bootstrap() {
      if (!normalizedCode) {
        setBootError("Некорректный код комнаты.");
        setBootLoading(false);
        return;
      }

      if (storedToken) {
        try {
          const data = await getMe(normalizedCode, storedToken);
          if (cancelled) return;
          setPlayer(data.player || null);
          setRoom(data.room || null);
          syncServerTime(data.room?.server_time || data.active_question?.server_time);
          if (data.cooldown_until) {
            applyCooldown(data.cooldown_until, null, Number(data.cooldown_seconds) || null);
          }
          if (data.active_question) {
            if (data.active_question.cooldown_until) {
              applyCooldown(
                data.active_question.cooldown_until,
                null,
                Number(data.active_question.cooldown_seconds) || null
              );
            }
            if (data.active_question.mode === "kaliningrad") {
              setKaliningradQuestion(data.active_question);
              if (typeof data.active_question.own_team_score === "number") {
                setKaliningradScore(data.active_question.own_team_score);
              }
              setKaliningradOpen(true);
            } else {
              setActiveQuestion(data.active_question);
            }
          }
          setBootLoading(false);
          return;
        } catch (err) {
          if (cancelled) return;
          if (err?.status === 401 || err?.code === "UNAUTHORIZED" || err?.status === 404) {
            setStoredPlayerToken(normalizedCode, "");
            setPlayerToken("");
            setPlayer(null);
          } else {
            setBootError(err?.message || "Не удалось восстановить сессию");
            setBootLoading(false);
            return;
          }
        }
      }

      try {
        const res = await getRoom(normalizedCode);
        if (cancelled) return;
        setRoom(res?.room || null);
        syncServerTime(res?.room?.server_time);
      } catch (err) {
        if (cancelled) return;
        setBootError(err?.message || "Комната не найдена");
      } finally {
        if (!cancelled) setBootLoading(false);
      }
    }

    bootstrap();
    return () => {
      cancelled = true;
    };
  }, [normalizedCode]);

  // Derive current player's team from latest room snapshot
  const myTeam = useMemo(() => {
    if (!room || !player) return null;
    const teams = Array.isArray(room.teams) ? room.teams : [];
    const byRoster = teams.find((t) =>
      (t.players || []).some((p) => String(p.id) === String(player.id))
    );
    if (byRoster) return byRoster;
    if (player.team_id != null) {
      return teams.find((t) => String(t.id) === String(player.team_id)) || null;
    }
    return null;
  }, [room, player]);

  useEffect(() => {
    myTeamRef.current = myTeam;
  }, [myTeam]);

  useEffect(() => {
    activeQuestionRef.current = activeQuestion;
  }, [activeQuestion]);

  useEffect(() => {
    kaliningradQuestionRef.current = kaliningradQuestion;
  }, [kaliningradQuestion]);

  // Актуальное число правильных ответов текущего игрока (из свежего снапшота команды и локального инкремента)
  const myCorrectAnswers = useMemo(() => {
    const localCount = player?.correct_answers ?? 0;
    if (myTeam && player) {
      const member = (myTeam.players || []).find((p) => String(p.id) === String(player.id));
      if (member && typeof member.correct_answers === "number") {
        return Math.max(member.correct_answers, localCount);
      }
    }
    return localCount;
  }, [myTeam, player]);

  // Socket.IO connection for authenticated player
  useEffect(() => {
    if (!normalizedCode || !playerToken || !player) {
      setSocketConnected(false);
      return undefined;
    }

    const socket = createRoomSocket({
      roomCode: normalizedCode,
      role: "player",
      playerToken,
    });
    socketRef.current = socket;

    socket.on("connect", () => setSocketConnected(true));
    socket.on("disconnect", () => setSocketConnected(false));

    socket.on("room:state", (snapshot) => {
      if (!snapshot) return;
      syncServerTime(snapshot.server_time);
      setRoom(snapshot);
      // Sync player's team_id and correct_answers from snapshot
      setPlayer((prev) => {
        if (!prev) return prev;
        for (const t of snapshot.teams || []) {
          const found = (t.players || []).find((p) => String(p.id) === String(prev.id));
          if (found) {
            return {
              ...prev,
              team_id: t.id,
              correct_answers: found.correct_answers ?? prev.correct_answers,
            };
          }
        }
        const unassigned = (snapshot.unassigned_players || []).find(
          (p) => String(p.id) === String(prev.id)
        );
        if (unassigned) {
          return { ...prev, team_id: null };
        }
        return prev;
      });
    });

    socket.on("room:error", (err) => {
      setQuestionSubmitting(false);
      setKaliningradSubmitting(false);
      if (err?.message) {
        showToast(err.message, "error", 4000);
      }
    });

    socket.on("room:deleted", (payload) => {
      clearPendingForfeit();
      setActiveQuestion(null);
      setHeldRegionQuestion(null);
      setKaliningradOpen(false);
      setKaliningradQuestion(null);
      setHeldKgdQuestion(null);
      setStoredPlayerToken(normalizedCode, "");
      setPlayerToken("");
      setPlayer(null);
      setRoom(null);
      setBootError(payload?.message || "Комната была удалена администратором.");
    });

    socket.on("player_kicked", (payload) => {
      const msg =
        payload?.message ||
        "Ведущий удалил вас из комнаты. Вы можете зарегистрироваться заново.";
      clearPendingForfeit();
      setActiveQuestion(null);
      setHeldRegionQuestion(null);
      setQuestionSubmitting(false);
      setKaliningradOpen(false);
      setKaliningradQuestion(null);
      setHeldKgdQuestion(null);
      setKaliningradSubmitting(false);
      setCooldownUntil(null);
      setCooldownDuration(null);
      setCooldownReason(null);
      setStoredPlayerToken(normalizedCode, "");
      try {
        sessionStorage.removeItem(`cd_player_token_${normalizedCode}`);
      } catch {
        // ignore storage errors
      }
      setPlayerToken("");
      setPlayer(null);
      setKickedNotice(msg);
      showToast(msg, "warning", 5000);
    });

    socket.on("selection:voting_opened", (payload) => {
      syncServerTime(payload?.server_time);
      setRoom((prev) =>
        prev
          ? {
              ...prev,
              server_time: payload?.server_time || prev.server_time,
              selection: {
                ...(prev.selection || {}),
                voting_open: Boolean(payload?.voting_open ?? true),
              },
            }
          : prev
      );
      showToast("Голосование открыто! Выберите стартовый регион на карте.", "success", 3500);
    });

    socket.on("selection:updated", (payload) => {
      setRoom((prev) => {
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
          events: prependUniqueEvent(prev.events, payload?.event),
        };
      });
      if (payload?.event?.message) {
        showToast(payload.event.message, "info", 3000);
      }
    });

    socket.on("region:updated", (payload) => {
      setRoom((prev) => {
        if (!prev) return prev;
        const nextRegions = { ...(prev.regions || {}) };
        if (payload?.region_id && payload?.region) {
          nextRegions[payload.region_id] = payload.region;
        }
        return {
          ...prev,
          regions: nextRegions,
          teams: payload?.teams ?? prev.teams,
          events: prependUniqueEvent(prev.events, payload?.event),
        };
      });
    });

    socket.on("region:left", (payload) => {
      if (!payload) return;
      syncServerTime(payload.server_time);
      const cdSecs = Number(payload.cooldown_seconds) || 0;
      if (payload.cooldown_until && cdSecs > 0) {
        applyCooldown(payload.cooldown_until, "leave", cdSecs);
        showToast(
          `Вы вышли из вопроса — штрафная пауза ${cdSecs} с (прогресс шкалы сохранён).`,
          "warning",
          4000
        );
      }
    });

    socket.on("region_access_lost", (payload) => {
      clearPendingForfeit();
      setQuestionSubmitting(false);
      setHeldRegionQuestion(null);
      setActiveQuestion(null);
      if (payload?.server_time) {
        syncServerTime(payload.server_time);
      }
      showToast(
        payload?.message ||
          "Ваша команда потеряла единственный граничащий регион — вы возвращены на карту без штрафа",
        "warning",
        5000
      );
    });

    socket.on("question:assigned", (payload) => {
      setQuestionSubmitting(false);
      syncServerTime(payload?.server_time);
      if (payload?.cooldown_until) {
        applyCooldown(payload.cooldown_until, null, Number(payload.cooldown_seconds) || null);
      }
      if (
        pendingForfeitRef.current &&
        payload?.attempt_id &&
        payload.attempt_id === pendingForfeitRef.current.attemptId
      ) {
        // Если после разморозки WebSocket сервер вернул тот же вопрос — немедленно досылаем forfeit
        emitForfeitQuestion(
          pendingForfeitRef.current.attemptId,
          pendingForfeitRef.current.questionId
        );
      } else {
        clearPendingForfeit();
      }
      setHeldRegionQuestion(null);
      setActiveQuestion(payload || null);
    });

    socket.on("question:result", (payload) => {
      setQuestionSubmitting(false);
      clearPendingForfeit();
      if (!payload) return;
      syncServerTime(payload.server_time || payload.next_question?.server_time);

      const isForfeited = Boolean(payload.forfeited || payload.reason === "left_page");
      const hasCooldown = Boolean(payload.cooldown_until && Number(payload.cooldown_seconds) > 0);
      if (hasCooldown) {
        applyCooldown(
          payload.cooldown_until,
          isForfeited ? "left_page" : payload.reason === "timeout" ? "timeout" : "wrong",
          Number(payload.cooldown_seconds)
        );
      }

      if (payload.battle_ended || !payload.next_question) {
        setHeldRegionQuestion(null);
        setActiveQuestion(null);
        if (isForfeited) {
          showToast(
            "Вы покинули страницу — ответ засчитан как неверный.",
            "error",
            4500
          );
        } else if (payload.battle_end_reason === "captured") {
          showToast("Регион захвачен!", "success", 3000);
        } else if (payload.battle_end_reason === "lost") {
          showToast("Битва за регион завершена.", "info", 3000);
        } else if (payload.reason === "timeout") {
          showToast("Время ответа истекло.", "error", 2500);
        }
      } else if (hasCooldown) {
        // Сохраняем текущий вопрос с заблокированными кнопками на время кулдауна,
        // а после истечения таймера сразу откроем next_question
        setHeldRegionQuestion(activeQuestionRef.current);
        setActiveQuestion(payload.next_question);
      } else {
        setHeldRegionQuestion(null);
        setActiveQuestion(payload.next_question);
      }
    });

    socket.on("kaliningrad:started", (payload) => {
      // Immediately close regular QuestionModal (cooldown is preserved!)
      setActiveQuestion(null);
      setHeldRegionQuestion(null);
      setQuestionSubmitting(false);
      syncServerTime(payload?.server_time);

      setRoom((prev) =>
        prev
          ? {
              ...prev,
              server_time: payload?.server_time || prev.server_time,
              timers: {
                ...(prev.timers || {}),
                kaliningrad_status: "active",
                kaliningrad_ends_at: payload?.ends_at || null,
              },
            }
          : prev
      );

      showToast("Начался 60-секундный блиц «Калининград»!", "warning", 5000);

      const team = myTeamRef.current;
      if (team && !team.is_eliminated) {
        setKaliningradOpen(true);
        socket.emit("kaliningrad:enter", {});
      }
    });

    socket.on("kaliningrad:question", (payload) => {
      setKaliningradSubmitting(false);
      if (!payload) return;
      syncServerTime(payload.server_time);
      if (payload.cooldown_until) {
        applyCooldown(payload.cooldown_until, null, Number(payload.cooldown_seconds) || null);
      }
      if (
        pendingForfeitRef.current &&
        payload.attempt_id &&
        payload.attempt_id === pendingForfeitRef.current.attemptId
      ) {
        emitForfeitQuestion(
          pendingForfeitRef.current.attemptId,
          pendingForfeitRef.current.questionId
        );
      } else {
        clearPendingForfeit();
      }
      setHeldKgdQuestion(null);
      setKaliningradQuestion(payload);
      if (typeof payload.own_team_score === "number") {
        setKaliningradScore(payload.own_team_score);
      }
      setKaliningradOpen(true);
    });

    socket.on("kaliningrad:result", (payload) => {
      setKaliningradSubmitting(false);
      clearPendingForfeit();
      if (!payload) return;
      syncServerTime(payload.server_time || payload.next_question?.server_time);
      if (typeof payload.own_team_score === "number") {
        setKaliningradScore(payload.own_team_score);
      }
      if (payload.is_correct && payload.reason === "answered") {
        setPlayer((prev) =>
          prev ? { ...prev, correct_answers: (prev.correct_answers ?? 0) + 1 } : prev
        );
      }
      const isForfeited = Boolean(payload.forfeited || payload.reason === "left_page");
      const hasCooldown = Boolean(payload.cooldown_until && Number(payload.cooldown_seconds) > 0);
      if (hasCooldown) {
        applyCooldown(
          payload.cooldown_until,
          isForfeited ? "left_page" : payload.reason === "timeout" ? "timeout" : "wrong",
          Number(payload.cooldown_seconds)
        );
      }
      if (payload.next_question) {
        if (hasCooldown) {
          setHeldKgdQuestion(kaliningradQuestionRef.current);
        } else {
          setHeldKgdQuestion(null);
        }
        setKaliningradQuestion(payload.next_question);
      } else {
        if (isForfeited) {
          showToast(
            "Вы покинули страницу — ответ засчитан как неверный.",
            "error",
            4500
          );
        }
        setHeldKgdQuestion(null);
        setKaliningradQuestion(null);
      }
    });

    socket.on("kaliningrad:team_score", (payload) => {
      if (typeof payload?.score === "number") {
        setKaliningradScore(payload.score);
      }
    });

    socket.on("kaliningrad:ended", (payload) => {
      clearPendingForfeit();
      setKaliningradOpen(false);
      setKaliningradQuestion(null);
      setHeldKgdQuestion(null);
      setKaliningradSubmitting(false);

      setRoom((prev) => {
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
          events: prependUniqueEvent(prev.events, payload?.event),
        };
      });

      if (payload?.event?.message) {
        showToast(payload.event.message, "success", 5000);
      } else {
        showToast("Блиц «Калининград» завершён!", "info", 4000);
      }
    });

    socket.on("game:finished", (payload) => {
      clearPendingForfeit();
      setActiveQuestion(null);
      setHeldRegionQuestion(null);
      setQuestionSubmitting(false);
      setKaliningradOpen(false);
      setKaliningradQuestion(null);
      setHeldKgdQuestion(null);
      setKaliningradSubmitting(false);
      setCooldownUntil(null);
      setCooldownDuration(null);
      setCooldownReason(null);

      if (payload?.room) {
        syncServerTime(payload.room.server_time);
        setRoom(payload.room);
      }
      if (payload?.leaderboard) {
        setFinalLeaderboard(payload.leaderboard);
      }
    });

    return () => {
      socket.disconnect();
      socketRef.current = null;
      setSocketConnected(false);
    };
  }, [
    normalizedCode,
    playerToken,
    player?.id,
    showToast,
    syncServerTime,
    applyCooldown,
    clearPendingForfeit,
    emitForfeitQuestion,
  ]);

  // Анти-чит: отслеживание ухода со страницы (visibilitychange + pagehide)
  // Активно ТОЛЬКО пока у игрока открыт активный неотвеченный вопрос (регион или блиц).
  const activeAttemptForAntiCheat = useMemo(() => {
    const isKgdActive = room?.timers?.kaliningrad_status === "active";
    if (
      kaliningradOpen &&
      isKgdActive &&
      kaliningradQuestion?.attempt_id &&
      kaliningradQuestion?.question
    ) {
      return {
        attemptId: kaliningradQuestion.attempt_id,
        questionId: kaliningradQuestion.question?.id ?? null,
        cooldownUntil: kaliningradQuestion.cooldown_until || null,
        submitting: kaliningradSubmitting,
      };
    }
    if (activeQuestion?.attempt_id && activeQuestion?.question) {
      return {
        attemptId: activeQuestion.attempt_id,
        questionId: activeQuestion.question?.id ?? null,
        cooldownUntil: activeQuestion.cooldown_until || null,
        submitting: questionSubmitting,
      };
    }
    return null;
  }, [
    room?.timers?.kaliningrad_status,
    kaliningradOpen,
    kaliningradQuestion,
    kaliningradSubmitting,
    activeQuestion,
    questionSubmitting,
  ]);

  useEffect(() => {
    if (!activeAttemptForAntiCheat || activeAttemptForAntiCheat.submitting) {
      return undefined;
    }

    const { attemptId, questionId, cooldownUntil: qCooldownUntil } = activeAttemptForAntiCheat;

    const isCurrentlyInCooldown = () => {
      const cdA = cooldownUntil ? getRemainingSeconds(cooldownUntil, serverOffsetMs) : 0;
      const cdB = qCooldownUntil ? getRemainingSeconds(qCooldownUntil, serverOffsetMs) : 0;
      return Math.max(cdA, cdB) > 0;
    };

    const triggerForfeit = () => {
      if (isCurrentlyInCooldown()) return;
      pendingForfeitRef.current = { attemptId, questionId };
      setPendingForfeitAttemptId(attemptId);
      emitForfeitQuestion(attemptId, questionId);
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        triggerForfeit();
      } else if (document.visibilityState === "visible") {
        // Защита от заморозки WebSocket на iOS/Android: если сервер ещё не подтвердил
        // forfeit для этого вопроса, немедленно повторяем отправку при возврате.
        if (pendingForfeitRef.current?.attemptId === attemptId) {
          emitForfeitQuestion(attemptId, pendingForfeitRef.current.questionId);
        }
      }
    };

    const handlePageHide = () => {
      triggerForfeit();
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    window.addEventListener("pagehide", handlePageHide);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      window.removeEventListener("pagehide", handlePageHide);
    };
  }, [activeAttemptForAntiCheat, cooldownUntil, serverOffsetMs, emitForfeitQuestion]);

  // Registration handler
  const handleJoinSubmit = async (e) => {
    e.preventDefault();
    const fName = firstName.trim();
    const lName = lastName.trim();
    if (!fName || !lName) {
      setJoinError("Введите имя и фамилию");
      return;
    }

    setJoinError("");
    setKickedNotice("");
    setJoining(true);
    try {
      const res = await joinRoom(normalizedCode, {
        first_name: fName,
        last_name: lName,
      });
      const newPlayer = res?.player;
      if (!newPlayer?.session_token) {
        throw new Error("Сервер не вернул токен сессии");
      }
      setStoredPlayerToken(normalizedCode, newPlayer.session_token);
      setPlayerToken(newPlayer.session_token);
      setPlayer(newPlayer);
      if (res?.room) {
        syncServerTime(res.room.server_time);
        setRoom(res.room);
      }
    } catch (err) {
      setJoinError(err?.message || "Не удалось присоединиться к комнате");
    } finally {
      setJoining(false);
    }
  };

  // Lobby actions
  const handleSelectTeam = (teamId) => {
    if (!socketRef.current) return;
    socketRef.current.emit("lobby:select_team", { team_id: teamId });
  };

  // Compute selectable region IDs for map highlighting
  const regionsMetaMap = useMemo(() => {
    const map = {};
    for (const r of regionsList) {
      if (r?.id) map[r.id] = r;
    }
    return map;
  }, [regionsList]);

  const selectableRegionIds = useMemo(() => {
    if (!room || !myTeam || myTeam.is_eliminated) return [];

    if (room.status === "starting_selection") {
      if (!room.selection?.voting_open || myTeam.start_region_locked) {
        return [];
      }
      const blocked = new Set(room.selection?.blocked_region_ids || []);
      blocked.add("RU-KGD");
      const allIds =
        regionsList.length > 0
          ? regionsList.map((r) => r.id)
          : Object.keys(room.regions || {});
      return allIds.filter((id) => !blocked.has(id));
    }

    if (room.status === "playing") {
      if (room.timers?.kaliningrad_status === "active") {
        return [];
      }
      const regionsState = room.regions || {};
      const scaleLength = room.config?.scale_length || 3;
      const myTeamIdStr = String(myTeam.id);
      const ownedIds = [];
      const selectable = new Set();

      for (const [regId, st] of Object.entries(regionsState)) {
        if (st?.owner_team_id != null && String(st.owner_team_id) === myTeamIdStr) {
          ownedIds.push(regId);
          // Свой регион доступен для защиты при активной дуэли ИЛИ для восстановления при повреждённой шкале
          const isDamaged =
            st.scale_team_id == null ||
            String(st.scale_team_id) !== myTeamIdStr ||
            (st.scale_value || 0) < scaleLength;
          if ((st.duel?.is_active || isDamaged) && !st.is_locked) {
            selectable.add(regId);
          }
        }
      }

      for (const ownedId of ownedIds) {
        const neighbors = regionsMetaMap[ownedId]?.neighbors || [];
        for (const neighborId of neighbors) {
          if (neighborId === "RU-KGD") continue;
          const neighborState = regionsState[neighborId];
          if (neighborState?.is_locked) continue;
          if (
            neighborState?.owner_team_id != null &&
            String(neighborState.owner_team_id) === myTeamIdStr
          ) {
            continue;
          }
          // Исключаем регионы, где уже идёт дуэль двух других команд (DUEL_TEAMS_FULL)
          if (neighborState?.duel?.is_active) {
            if (neighborState.owner_team_id != null) {
              const attackerId = neighborState.duel.attacker_team_id;
              if (attackerId != null && String(attackerId) !== myTeamIdStr) {
                continue;
              }
            } else {
              const duelTeams = (neighborState.duel.teams || []).map(String);
              if (duelTeams.length >= 2 && !duelTeams.includes(myTeamIdStr)) {
                continue;
              }
            }
          }
          selectable.add(neighborId);
        }
      }

      return Array.from(selectable);
    }

    return [];
  }, [room, myTeam, regionsList, regionsMetaMap]);

  // Map click handler
  const handleRegionClick = useCallback(
    (regionId) => {
      if (!room || !socketRef.current) return;

      if (room.status === "starting_selection") {
        if (!room.selection?.voting_open) {
          showToast("Идёт 20-секундное обсуждение. Голосование откроется после таймера.", "warning");
          return;
        }
        if (!myTeam || myTeam.is_eliminated) {
          showToast("Ваша команда не участвует в выборе.", "error");
          return;
        }
        if (myTeam.start_region_locked) {
          showToast("Стартовый регион вашей команды уже зафиксирован.", "info");
          return;
        }
        socketRef.current.emit("selection:vote", { region_id: regionId });
        return;
      }

      if (room.status === "playing") {
        if (room.timers?.kaliningrad_status === "active") {
          showToast("Сейчас идёт блиц «Калининград»! Обычные атаки приостановлены.", "warning");
          return;
        }
        if (!myTeam || myTeam.is_eliminated) {
          showToast("Вы находитесь в режиме наблюдения.", "info");
          return;
        }
        socketRef.current.emit("region:enter", { region_id: regionId });
      }
    },
    [room, myTeam, showToast]
  );

  // Regular question handlers
  const handleQuestionAnswer = useCallback((attemptId, optionIndex) => {
    if (!socketRef.current) return;
    setQuestionSubmitting(true);
    socketRef.current.emit("question:answer", {
      attempt_id: attemptId,
      option_index: optionIndex,
    });
  }, []);

  const handleCloseQuestion = useCallback(() => {
    if (socketRef.current && activeQuestion?.region_id) {
      socketRef.current.emit("region:leave", { region_id: activeQuestion.region_id });
    }
    setActiveQuestion(null);
    setHeldRegionQuestion(null);
    setQuestionSubmitting(false);
  }, [activeQuestion?.region_id]);

  // Kaliningrad blitz handlers
  const handleEnterKaliningrad = useCallback(() => {
    if (!socketRef.current || !myTeam || myTeam.is_eliminated) return;
    setKaliningradOpen(true);
    socketRef.current.emit("kaliningrad:enter", {});
  }, [myTeam]);

  const handleKaliningradAnswer = useCallback((attemptId, optionIndex) => {
    if (!socketRef.current) return;
    setKaliningradSubmitting(true);
    socketRef.current.emit("kaliningrad:answer", {
      attempt_id: attemptId,
      option_index: optionIndex,
    });
  }, []);

  // --- Render states ---

  if (bootLoading) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center p-6">
        <div className="w-10 h-10 rounded-full border-2 border-sky-400 border-t-transparent animate-spin mb-4" />
        <p className="text-sm text-slate-400">Подключение к комнате {normalizedCode}...</p>
      </div>
    );
  }

  if (bootError) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center p-6 text-center">
        <div className="w-full max-w-sm bg-slate-900 border border-slate-800 rounded-2xl p-6">
          <AlertCircle className="w-10 h-10 text-red-400 mx-auto mb-3" />
          <h1 className="text-lg font-bold text-white mb-1">Ошибка входа</h1>
          <p className="text-sm text-slate-400 mb-5">{bootError}</p>
          <Link
            to="/"
            className="inline-flex items-center justify-center w-full rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 font-bold py-2.5 text-sm transition"
          >
            Вернуться на главную
          </Link>
        </div>
      </div>
    );
  }

  // Registration screen (no password)
  if (!player || !playerToken) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center p-4">
        <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 shadow-2xl">
          <div className="flex items-center justify-between gap-2 mb-5">
            <div>
              <span className="text-xs font-semibold uppercase tracking-wider text-sky-400">
                Комната {normalizedCode}
              </span>
              <h1 className="text-xl font-extrabold text-white mt-0.5">
                Регистрация игрока
              </h1>
            </div>
            <div className="w-10 h-10 rounded-xl bg-sky-500/15 border border-sky-500/30 flex items-center justify-center text-sky-400">
              <UserPlus className="w-5 h-5" />
            </div>
          </div>

          <p className="text-sm text-slate-400 mb-5">
            Введите имя и фамилию, чтобы присоединиться к игре. Пароль не требуется.
          </p>

          {kickedNotice && (
            <div
              role="status"
              className="mb-4 rounded-xl bg-amber-500/15 border border-amber-400/40 px-3.5 py-2.5 text-sm text-amber-200"
            >
              {kickedNotice}
            </div>
          )}

          <form onSubmit={handleJoinSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="player-first-name"
                className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-1.5"
              >
                Имя
              </label>
              <input
                id="player-first-name"
                type="text"
                autoComplete="given-name"
                required
                maxLength={40}
                value={firstName}
                onChange={(e) => {
                  setFirstName(e.target.value);
                  if (joinError) setJoinError("");
                }}
                placeholder="Иван"
                className="w-full rounded-xl bg-slate-950 border border-slate-700 px-4 py-3 text-base text-white placeholder:text-slate-600 focus:outline-none focus:ring-2 focus:ring-sky-500"
              />
            </div>

            <div>
              <label
                htmlFor="player-last-name"
                className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-1.5"
              >
                Фамилия
              </label>
              <input
                id="player-last-name"
                type="text"
                autoComplete="family-name"
                required
                maxLength={40}
                value={lastName}
                onChange={(e) => {
                  setLastName(e.target.value);
                  if (joinError) setJoinError("");
                }}
                placeholder="Петров"
                className="w-full rounded-xl bg-slate-950 border border-slate-700 px-4 py-3 text-base text-white placeholder:text-slate-600 focus:outline-none focus:ring-2 focus:ring-sky-500"
              />
            </div>

            {joinError && (
              <div className="rounded-xl bg-red-500/10 border border-red-500/30 px-3.5 py-2.5 text-sm text-red-300">
                {joinError}
              </div>
            )}

            <button
              type="submit"
              disabled={joining}
              className="w-full rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 font-bold py-3.5 text-base transition"
            >
              {joining ? "Вход..." : "Войти в игру"}
            </button>
          </form>

          <div className="mt-5 pt-4 border-t border-slate-800 text-center">
            <Link to="/" className="text-xs text-slate-400 hover:text-slate-200 transition">
              ← Ввести другой код комнаты
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const status = room?.status || "lobby";
  const maxPerTeam = room?.config?.max_players_per_team || 5;
  const kaliningradActive =
    status === "playing" && room?.timers?.kaliningrad_status === "active";
  const votingOpen = Boolean(room?.selection?.voting_open);

  const activeRegionState = activeQuestion?.region_id
    ? room?.regions?.[activeQuestion.region_id] || null
    : null;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top sticky header (mobile-first) */}
      <header className="sticky top-0 z-30 bg-slate-950/90 backdrop-blur border-b border-slate-800/90">
        <div className="max-w-6xl mx-auto px-3 sm:px-5 py-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div
              className="w-3.5 h-3.5 rounded-full shrink-0 border border-white/20"
              style={{ backgroundColor: myTeam?.color || "#64748B" }}
            />
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="font-mono font-bold text-xs text-sky-400 tracking-wider">
                  {normalizedCode}
                </span>
                <span className="text-slate-600">·</span>
                <span className="text-xs sm:text-sm font-bold text-white truncate">
                  {myTeam ? myTeam.name : "Без команды"}
                </span>
              </div>
              <div className="text-[11px] text-slate-400 truncate">
                {formatPlayerName(player)}
                {myTeam ? ` · ${myTeam.regions_count ?? 0} ${pluralize(myTeam.regions_count ?? 0, "регион", "региона", "регионов")}` : ""}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {status === "playing" && room?.timers?.game_ends_at && (
              <CountdownTimer
                endsAt={room.timers.game_ends_at}
                serverTime={room.server_time}
                serverOffsetMs={serverOffsetMs}
                size="sm"
                urgentThreshold={60}
              />
            )}
            {status === "starting_selection" &&
              !votingOpen &&
              room?.timers?.selection_discussion_ends_at && (
                <CountdownTimer
                  endsAt={room.timers.selection_discussion_ends_at}
                  serverTime={room.server_time}
                  serverOffsetMs={serverOffsetMs}
                  size="sm"
                  urgentThreshold={5}
                />
              )}
            <button
              type="button"
              onClick={() => setHelpOpen(true)}
              aria-label="Подсказки"
              title="Подсказки"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700/90 text-xs font-semibold text-sky-300 hover:text-sky-200 transition"
            >
              <HelpCircle className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden xs:inline sm:inline">Подсказки</span>
            </button>
            <span
              title={socketConnected ? "Подключено" : "Переподключение..."}
              className={`p-1.5 rounded-lg border ${
                socketConnected
                  ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
                  : "bg-red-500/10 border-red-500/30 text-red-400"
              }`}
            >
              {socketConnected ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
            </span>
          </div>
        </div>
      </header>

      {/* Toast notification */}
      {toast && (
        <div className="fixed top-16 left-1/2 -translate-x-1/2 z-40 w-[calc(100%-1.5rem)] max-w-md pointer-events-none">
          <div
            className={`rounded-xl px-4 py-2.5 text-sm font-medium shadow-xl border backdrop-blur ${
              toast.tone === "error"
                ? "bg-red-950/90 border-red-500/50 text-red-200"
                : toast.tone === "success"
                ? "bg-emerald-950/90 border-emerald-500/50 text-emerald-200"
                : toast.tone === "warning"
                ? "bg-amber-950/90 border-amber-500/50 text-amber-200"
                : "bg-slate-900/95 border-slate-700 text-slate-100"
            }`}
          >
            {toast.message}
          </div>
        </div>
      )}

      {/* Main phase body */}
      <main className="flex-1 max-w-6xl w-full mx-auto px-3 sm:px-5 py-4 space-y-4">
        {/* === LOBBY PHASE === */}
        {status === "lobby" && (
          <div className="space-y-4">
            <div className="rounded-2xl bg-slate-900 border border-slate-800 p-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-extrabold text-white">Выбор команды</h2>
                <p className="text-xs sm:text-sm text-slate-400 mt-0.5">
                  Выберите команду до старта игры. Вы можете сменить команду или выйти в любой момент.
                </p>
              </div>
              {myTeam && (
                <button
                  type="button"
                  onClick={() => handleSelectTeam(null)}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200 transition"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  <span>Выйти из команды</span>
                </button>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {(room?.teams || []).map((team) => {
                const members = team.players || [];
                const isMine = myTeam && String(myTeam.id) === String(team.id);
                const freeSlots = Math.max(0, maxPerTeam - members.length);
                const isFull = freeSlots === 0 && !isMine;

                return (
                  <div
                    key={team.id}
                    className={`rounded-2xl border p-4 flex flex-col justify-between transition ${
                      isMine
                        ? "bg-slate-900 border-sky-400/70 shadow-lg shadow-sky-950/30"
                        : "bg-slate-900/80 border-slate-800"
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2 pb-3 border-b border-slate-800/80">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span
                            className="w-4 h-4 rounded-full shrink-0"
                            style={{ backgroundColor: team.color }}
                          />
                          <h3 className="font-bold text-base text-white truncate">{team.name}</h3>
                        </div>
                        <span
                          className={`text-xs font-semibold px-2 py-0.5 rounded-full shrink-0 ${
                            freeSlots > 0
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "bg-slate-800 text-slate-400"
                          }`}
                        >
                          {freeSlots > 0
                            ? `Свободно: ${freeSlots}`
                            : "Заполнена"}
                        </span>
                      </div>

                      <div className="mt-3 space-y-1.5 min-h-[56px]">
                        {members.length === 0 ? (
                          <p className="text-xs text-slate-500 italic">
                            Пока нет участников — станьте первым!
                          </p>
                        ) : (
                          members.map((m) => {
                            const isMe = String(m.id) === String(player.id);
                            return (
                              <div
                                key={m.id}
                                className={`flex items-center justify-between text-xs sm:text-sm px-2.5 py-1.5 rounded-lg ${
                                  isMe
                                    ? "bg-sky-500/15 text-sky-200 font-semibold border border-sky-500/30"
                                    : "bg-slate-950/60 text-slate-300"
                                }`}
                              >
                                <span className="truncate">{formatPlayerName(m)}</span>
                                {isMe && <span className="text-[10px] uppercase ml-2">Вы</span>}
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>

                    <div className="mt-4 pt-3 border-t border-slate-800/60">
                      {isMine ? (
                        <button
                          type="button"
                          onClick={() => handleSelectTeam(null)}
                          className="w-full rounded-xl py-2.5 text-xs font-bold bg-slate-800 hover:bg-slate-700 text-slate-200 transition"
                        >
                          Вы в этой команде · Выйти
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={isFull}
                          onClick={() => handleSelectTeam(team.id)}
                          className="w-full rounded-xl py-2.5 text-xs font-bold bg-sky-500 hover:bg-sky-400 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-slate-950 transition"
                        >
                          {isFull
                            ? "Нет свободных мест"
                            : myTeam
                            ? "Перейти в эту команду"
                            : "Вступить в команду"}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {room?.unassigned_players?.length > 0 && (
              <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">
                  <Users className="w-4 h-4" />
                  <span>Ожидают выбора команды ({room.unassigned_players.length})</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {room.unassigned_players.map((p) => (
                    <span
                      key={p.id}
                      className="text-xs px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-slate-300"
                    >
                      {formatPlayerName(p)}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* === STARTING SELECTION PHASE === */}
        {status === "starting_selection" && (
          <div className="space-y-3">
            {!votingOpen ? (
              <div className="rounded-2xl bg-amber-500/10 border border-amber-500/40 p-4 flex flex-col sm:flex-row items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <Lock className="w-6 h-6 text-amber-400 shrink-0" />
                  <div>
                    <h2 className="text-base font-extrabold text-amber-200">
                      Обсуждение стартового региона (20 с)
                    </h2>
                    <p className="text-xs sm:text-sm text-amber-100/80">
                      Договоритесь с командой, откуда начнёте захват. Клики по карте откроются после таймера.
                    </p>
                  </div>
                </div>
                {room?.timers?.selection_discussion_ends_at && (
                  <CountdownTimer
                    endsAt={room.timers.selection_discussion_ends_at}
                    serverTime={room.server_time}
                    serverOffsetMs={serverOffsetMs}
                    size="lg"
                    urgentThreshold={5}
                  />
                )}
              </div>
            ) : myTeam?.start_region_locked ? (
              <div className="rounded-2xl bg-emerald-500/10 border border-emerald-500/40 p-4 flex items-center gap-3">
                <CheckCircle2 className="w-6 h-6 text-emerald-400 shrink-0" />
                <div>
                  <h2 className="text-base font-bold text-emerald-200">
                    Стартовый регион команды зафиксирован!
                  </h2>
                  <p className="text-xs sm:text-sm text-emerald-100/80">
                    Ожидайте, пока остальные команды завершат выбор и ведущий запустит игру.
                  </p>
                </div>
              </div>
            ) : (
              <div className="rounded-2xl bg-sky-500/10 border border-sky-500/40 p-4 flex items-center gap-3">
                <MapPin className="w-6 h-6 text-sky-400 shrink-0" />
                <div>
                  <h2 className="text-base font-bold text-sky-200">
                    Голосование открыто!
                  </h2>
                  <p className="text-xs sm:text-sm text-sky-100/80">
                    Нажмите на доступный субъект на карте, чтобы отдать голос за старт команды.
                  </p>
                </div>
              </div>
            )}

            <div className="relative rounded-2xl overflow-hidden border border-slate-800 bg-slate-900/70 h-[58vh] sm:h-[65vh] min-h-[340px]">
              <RussiaMap
                room={room}
                regionsMeta={regionsList}
                mode="selection"
                currentTeamId={myTeam?.id ?? null}
                selectableRegionIds={selectableRegionIds}
                onRegionClick={handleRegionClick}
                className="w-full h-full"
              />
              {!votingOpen && (
                <div
                  className="absolute inset-0 z-10 bg-slate-950/25 cursor-not-allowed"
                  aria-hidden="true"
                />
              )}
            </div>
          </div>
        )}

        {/* === PLAYING PHASE === */}
        {status === "playing" && (
          <div className="space-y-3">
            {/* Kaliningrad active notification banner */}
            {kaliningradActive && (
              <div className="rounded-2xl bg-gradient-to-r from-amber-500/20 via-orange-500/15 to-amber-500/20 border border-amber-400/60 p-4 flex flex-col sm:flex-row items-center justify-between gap-3 shadow-lg shadow-amber-950/30">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-amber-500/20 border border-amber-400/40 flex items-center justify-center text-amber-300 shrink-0 animate-pulse">
                    <Flame className="w-5 h-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-extrabold text-amber-200">
                      Ивент: Калининград! (60 секунд)
                    </h2>
                    <p className="text-xs sm:text-sm text-amber-100/85">
                      Обычные атаки приостановлены. Отвечайте на вопросы — победит команда с наибольшим счётом!
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2.5 shrink-0 w-full sm:w-auto justify-between sm:justify-end">
                  {myTeam && !myTeam.is_eliminated && (
                    <span className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-950/75 border border-amber-400/30 text-xs sm:text-sm font-bold text-amber-200 tabular-nums">
                      <Trophy className="w-4 h-4 text-amber-300" />
                      <span>Счёт: {kaliningradScore}</span>
                    </span>
                  )}
                  {room?.timers?.kaliningrad_ends_at && (
                    <CountdownTimer
                      endsAt={room.timers.kaliningrad_ends_at}
                      serverTime={room.server_time}
                      serverOffsetMs={serverOffsetMs}
                      size="md"
                      urgentThreshold={10}
                    />
                  )}
                  {myTeam && !myTeam.is_eliminated && (
                    <button
                      type="button"
                      onClick={handleEnterKaliningrad}
                      className="rounded-xl px-4 py-2.5 bg-amber-400 hover:bg-amber-300 text-slate-950 font-extrabold text-sm transition"
                    >
                      Участвовать
                    </button>
                  )}
                </div>
              </div>
            )}

            {/* Eliminated or spectator banner */}
            {(!myTeam || myTeam.is_eliminated) && (
              <div className="rounded-2xl bg-slate-900 border border-slate-800 px-4 py-3 flex items-center gap-2.5 text-sm text-slate-300">
                <ShieldAlert className="w-5 h-5 text-slate-400 shrink-0" />
                <span>
                  {myTeam?.is_eliminated
                    ? "Ваша команда выбыла из борьбы за территории. Вы можете наблюдать за картой."
                    : "Вы не состоите в команде — включён режим наблюдения."}
                </span>
              </div>
            )}

            {/* Team status bar */}
            {myTeam && !myTeam.is_eliminated && (
              <div className="rounded-2xl bg-slate-900/85 border border-slate-800 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs sm:text-sm">
                <div className="flex items-center gap-2">
                  <Swords className="w-4 h-4 text-sky-400 shrink-0" />
                  <span className="text-slate-300">
                    Нажмите на подсвеченный соседний регион для атаки или на свой регион под атакой для защиты.
                  </span>
                </div>
                <div className="flex items-center gap-3 font-semibold text-slate-200 shrink-0">
                  <span>
                    Территорий: {myTeam.regions_count ?? 0} ({formatPercent(myTeam.regions_percent)})
                  </span>
                  <span className="text-sky-400">
                    Верных ответов: {myCorrectAnswers}
                  </span>
                </div>
              </div>
            )}

            {/* Interactive Russia Map (текущий общий зачёт скрыт у игроков во время playing) */}
            <div className="rounded-2xl overflow-hidden border border-slate-800 bg-slate-900/70 h-[64vh] sm:h-[72vh] min-h-[360px]">
              <RussiaMap
                room={room}
                regionsMeta={regionsList}
                mode="player"
                currentTeamId={myTeam?.id ?? null}
                selectableRegionIds={selectableRegionIds}
                onRegionClick={handleRegionClick}
                className="w-full h-full"
              />
            </div>
          </div>
        )}

        {/* === FINISHED PHASE === */}
        {status === "finished" && (
          <div className="space-y-5">
            <div className="rounded-2xl bg-gradient-to-r from-slate-900 via-blue-950/40 to-red-950/30 border border-slate-700/80 p-5 text-center">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-amber-500/15 border border-amber-400/40 text-amber-300 text-xs font-bold uppercase tracking-wider mb-2">
                <Trophy className="w-4 h-4" />
                <span>{STATUS_LABELS.finished}</span>
              </div>
              <h2 className="text-2xl sm:text-3xl font-extrabold text-white">
                Итоги «Гонки за регионами»
              </h2>
              <p className="text-sm text-slate-300 mt-1">
                Спасибо за участие! Ниже — финальная карта и двойной лидерборд.
              </p>
            </div>

            <div className="rounded-2xl overflow-hidden border border-slate-800 bg-slate-900/70 h-[42vh] sm:h-[52vh] min-h-[260px]">
              <RussiaMap
                room={room}
                regionsMeta={regionsList}
                mode="projector"
                showTricolor={true}
                className="w-full h-full"
              />
            </div>

            <DualLeaderboard
              teams={finalLeaderboard?.teams || room?.teams || []}
              highlightTeamId={myTeam?.id ?? null}
              title="Финальный лидерборд"
              showPersonal={true}
            />
          </div>
        )}
      </main>

      {/* Regular Question Modal (auto-closes on kaliningrad:started) */}
      <QuestionModal
        questionPayload={activeQuestion}
        heldQuestion={heldRegionQuestion}
        regionState={activeRegionState}
        currentTeamId={myTeam?.id ?? null}
        teams={room?.teams || []}
        scaleLength={room?.config?.scale_length || 3}
        submitting={questionSubmitting}
        forfeitPending={Boolean(
          pendingForfeitAttemptId && activeQuestion?.attempt_id === pendingForfeitAttemptId
        )}
        serverOffsetMs={serverOffsetMs}
        cooldownUntil={cooldownUntil}
        cooldownDuration={cooldownDuration}
        cooldownReason={cooldownReason}
        onCooldownEnd={handleCooldownEnd}
        onOpenHelp={() => setHelpOpen(true)}
        onAnswer={handleQuestionAnswer}
        onClose={handleCloseQuestion}
      />

      {/* Kaliningrad Blitz Modal (shows ONLY global timer and own team score) */}
      <KaliningradModal
        isOpen={kaliningradOpen && kaliningradActive}
        questionPayload={kaliningradQuestion}
        heldQuestion={heldKgdQuestion}
        endsAt={room?.timers?.kaliningrad_ends_at || null}
        serverTime={room?.server_time || null}
        serverOffsetMs={serverOffsetMs}
        cooldownUntil={cooldownUntil}
        cooldownDuration={cooldownDuration}
        cooldownReason={cooldownReason}
        ownTeamScore={kaliningradScore}
        teamName={myTeam?.name || ""}
        teamColor={myTeam?.color || "#F59E0B"}
        submitting={kaliningradSubmitting}
        forfeitPending={Boolean(
          pendingForfeitAttemptId && kaliningradQuestion?.attempt_id === pendingForfeitAttemptId
        )}
        onCooldownEnd={handleCooldownEnd}
        onOpenHelp={() => setHelpOpen(true)}
        onAnswer={handleKaliningradAnswer}
        onClose={() => {
          setHeldKgdQuestion(null);
          setKaliningradOpen(false);
        }}
      />

      {/* Player Help / Rules Modal (accessible without resetting active question) */}
      <HelpModal isOpen={helpOpen} onClose={() => setHelpOpen(false)} />
    </div>
  );
}
