import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Clock, HelpCircle, Shield, Swords, X } from "lucide-react";
import { buildTeamsMap, computeServerOffsetMs, getRemainingSeconds } from "../lib/format.js";

const OPTION_LETTERS = ["A", "B", "C", "D"];
const FALLBACK_COOLDOWN_SECONDS = 20;

function preventCopyEvent(e) {
  e.preventDefault();
}

function pickLaterIso(a, b) {
  const ma = a ? Date.parse(a) : NaN;
  const mb = b ? Date.parse(b) : NaN;
  if (Number.isNaN(ma)) return Number.isNaN(mb) ? null : b;
  if (Number.isNaN(mb)) return a;
  return mb > ma ? b : a;
}

export default function QuestionModal({
  questionPayload,
  heldQuestion = null,
  regionState = null,
  currentTeamId = null,
  teams = [],
  scaleLength = 3,
  submitting = false,
  forfeitPending = false,
  serverOffsetMs = null,
  cooldownUntil = null,
  cooldownDuration = null,
  cooldownReason = null,
  onCooldownEnd,
  onOpenHelp,
  onAnswer,
  onClose,
}) {
  const [selectedIndex, setSelectedIndex] = useState(null);
  const [remainingSec, setRemainingSec] = useState(30);
  const [cooldownRemainingSec, setCooldownRemainingSec] = useState(0);
  const cooldownNotifiedRef = useRef(null);

  const attemptId = questionPayload?.attempt_id || null;
  const expiresAt = questionPayload?.expires_at || null;
  const serverTime = questionPayload?.server_time || null;
  const durationSeconds = questionPayload?.duration_seconds || 30;
  const effectiveCooldownUntil = useMemo(
    () => pickLaterIso(cooldownUntil, questionPayload?.cooldown_until),
    [cooldownUntil, questionPayload?.cooldown_until]
  );
  const cooldownTotalSeconds = useMemo(() => {
    const fromProp = Number(cooldownDuration) || 0;
    const fromPayload = Number(questionPayload?.cooldown_seconds) || 0;
    const best = Math.max(fromProp, fromPayload, cooldownRemainingSec);
    return best > 0 ? best : FALLBACK_COOLDOWN_SECONDS;
  }, [cooldownDuration, questionPayload?.cooldown_seconds, cooldownRemainingSec]);

  const teamsMap = useMemo(() => buildTeamsMap(teams), [teams]);

  const effectiveOffsetMs = useMemo(() => {
    if (typeof serverOffsetMs === "number" && Number.isFinite(serverOffsetMs)) {
      return serverOffsetMs;
    }
    return computeServerOffsetMs(serverTime);
  }, [serverOffsetMs, serverTime]);

  // Reset selected option when a new question arrives or when a submission error resets submitting
  useEffect(() => {
    setSelectedIndex(null);
  }, [attemptId]);

  useEffect(() => {
    if (!submitting && cooldownRemainingSec === 0) {
      setSelectedIndex(null);
    }
  }, [submitting, cooldownRemainingSec]);

  // Countdown synced to serverOffsetMs (question timer + persistent cooldown timer)
  useEffect(() => {
    if (!questionPayload) {
      setCooldownRemainingSec(0);
      return undefined;
    }

    const update = () => {
      const cdSec = effectiveCooldownUntil
        ? getRemainingSeconds(effectiveCooldownUntil, effectiveOffsetMs)
        : 0;
      setCooldownRemainingSec(cdSec);

      if (cdSec === 0 && effectiveCooldownUntil && cooldownNotifiedRef.current !== effectiveCooldownUntil) {
        cooldownNotifiedRef.current = effectiveCooldownUntil;
        if (typeof onCooldownEnd === "function") {
          onCooldownEnd();
        }
      }

      if (expiresAt) {
        const rawRemaining = getRemainingSeconds(expiresAt, effectiveOffsetMs);
        setRemainingSec(cdSec > 0 ? durationSeconds : Math.min(durationSeconds, rawRemaining));
      } else {
        setRemainingSec(durationSeconds);
      }
    };

    update();
    const id = window.setInterval(update, 200);
    return () => window.clearInterval(id);
  }, [
    questionPayload,
    expiresAt,
    durationSeconds,
    effectiveCooldownUntil,
    effectiveOffsetMs,
    onCooldownEnd,
  ]);

  // Intercept Ctrl+C / Cmd+C / Ctrl+X / Cmd+X / Ctrl+A (including Russian keyboard layout via e.code)
  useEffect(() => {
    if (!questionPayload) return undefined;

    const handleKeyDown = (e) => {
      const mod = e.ctrlKey || e.metaKey;
      if (!mod) return;
      const key = String(e.key || "").toLowerCase();
      const code = e.code;
      if (
        key === "c" ||
        key === "с" ||
        key === "x" ||
        key === "ч" ||
        key === "a" ||
        key === "ф" ||
        code === "KeyC" ||
        code === "KeyX" ||
        code === "KeyA"
      ) {
        e.preventDefault();
        e.stopPropagation();
      }
    };

    const handleCopyOrCut = (e) => {
      e.preventDefault();
    };

    window.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("copy", handleCopyOrCut, true);
    window.addEventListener("cut", handleCopyOrCut, true);
    return () => {
      window.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("copy", handleCopyOrCut, true);
      window.removeEventListener("cut", handleCopyOrCut, true);
    };
  }, [questionPayload]);

  if (!questionPayload || !questionPayload.question) {
    return null;
  }

  const isOnCooldown = cooldownRemainingSec > 0;
  // Во время кулдауна: если только что ошиблись в этом окне, показываем прежний вопрос с заблокированными кнопками
  // (без правильного ответа и пояснений); если переоткрыли/сменили регион — скрываем новый вопрос до конца паузы.
  const displayPayload = isOnCooldown && heldQuestion?.question ? heldQuestion : questionPayload;
  const hideQuestionForCooldown = isOnCooldown && !heldQuestion?.question;

  const { region_name: regionName, question } = displayPayload;
  const options = Array.isArray(question?.options) ? question.options.slice(0, 4) : [];
  const progressPct = Math.max(0, Math.min(100, (remainingSec / durationSeconds) * 100));
  const cooldownPct = Math.max(
    0,
    Math.min(100, (cooldownRemainingSec / cooldownTotalSeconds) * 100)
  );
  const isUrgent = !isOnCooldown && remainingSec <= 7;

  const scaleCells =
    Array.isArray(regionState?.scale_cells) && regionState.scale_cells.length > 0
      ? regionState.scale_cells
      : Array.from({ length: scaleLength }, () => null);

  const isDuel = Boolean(regionState?.duel?.is_active);
  const isOwnRegion =
    currentTeamId != null &&
    regionState?.owner_team_id != null &&
    String(regionState.owner_team_id) === String(currentTeamId);

  const handleOptionClick = (idx) => {
    if (isOnCooldown || submitting || forfeitPending || selectedIndex !== null || !attemptId) return;
    setSelectedIndex(idx);
    if (typeof onAnswer === "function") {
      onAnswer(attemptId, idx);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-slate-950/85 backdrop-blur-sm p-0 sm:p-4 select-none"
      style={{
        userSelect: "none",
        WebkitUserSelect: "none",
        WebkitTouchCallout: "none",
      }}
      onContextMenu={preventCopyEvent}
      onCopy={preventCopyEvent}
      onCut={preventCopyEvent}
      onDragStart={preventCopyEvent}
    >
      <div className="w-full sm:max-w-xl bg-slate-900 border-t sm:border border-slate-700/80 rounded-t-3xl sm:rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[94vh]">
        {/* Header: Region Name + Timer + Close */}
        <div className="px-4 sm:px-6 pt-4 pb-3 bg-slate-950/70 border-b border-slate-800">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-sky-400">
                {isDuel ? (
                  <>
                    <Swords className="w-3.5 h-3.5 text-amber-400" />
                    <span className="text-amber-300">Дуэль за регион</span>
                  </>
                ) : (
                  <>
                    <Shield className="w-3.5 h-3.5" />
                    <span>Битва за субъект</span>
                  </>
                )}
              </div>
              <h2 className="mt-0.5 text-lg sm:text-xl font-extrabold text-white leading-snug truncate">
                {questionPayload.region_name || regionName || questionPayload.region_id}
              </h2>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <div
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border font-mono font-bold text-base tabular-nums ${
                  isOnCooldown
                    ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
                    : isUrgent
                    ? "bg-red-500/20 border-red-500/50 text-red-300 animate-pulse"
                    : "bg-slate-900 border-slate-700 text-slate-100"
                }`}
              >
                <Clock className="w-4 h-4" />
                <span>{isOnCooldown ? `Пауза ${cooldownRemainingSec}с` : `${remainingSec}с`}</span>
              </div>

              {typeof onOpenHelp === "function" && (
                <button
                  type="button"
                  onClick={onOpenHelp}
                  aria-label="Подсказки"
                  title="Подсказки"
                  className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-sky-300 hover:text-sky-200 transition"
                >
                  <HelpCircle className="w-5 h-5" />
                </button>
              )}

              <button
                type="button"
                onClick={onClose}
                aria-label="Закрыть окно вопроса"
                className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white transition"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
          </div>

          {/* Timer progress bar */}
          <div className="mt-3 h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
            <div
              className={`h-full transition-all duration-300 ${
                isOnCooldown ? "bg-amber-400" : isUrgent ? "bg-red-500" : "bg-sky-400"
              }`}
              style={{ width: `${isOnCooldown ? cooldownPct : progressPct}%` }}
            />
          </div>

          {/* Compact control scale indicator */}
          <div className="mt-2.5 flex items-center gap-1.5">
            <span className="text-[11px] text-slate-400 mr-1">Шкала:</span>
            {scaleCells.map((cellTeamId, idx) => {
              const team = cellTeamId != null ? teamsMap[String(cellTeamId)] : null;
              return (
                <span
                  key={idx}
                  className="h-2.5 flex-1 rounded-full border border-slate-700 transition-colors"
                  style={{
                    backgroundColor: team?.color || "rgba(30, 41, 59, 0.9)",
                  }}
                />
              );
            })}
          </div>
        </div>

        {/* Forfeit / Cooldown visual banner (no correct answer or explanation shown) */}
        {(forfeitPending || isOnCooldown) && (
          <div className="px-4 sm:px-6 py-3 bg-red-500/15 border-b border-red-500/35 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <AlertTriangle className="w-5 h-5 text-red-400 shrink-0" />
              <div className="min-w-0">
                <div className="text-sm font-bold text-red-200">
                  {forfeitPending || cooldownReason === "left_page"
                    ? "Вы покинули страницу — ответ засчитан как неверный"
                    : cooldownReason === "timeout"
                    ? "Время ответа истекло"
                    : cooldownReason === "leave"
                    ? "Штрафная пауза за выход из вопроса"
                    : "Неверный ответ — штрафная пауза"}
                </div>
                <div className="text-xs text-red-200/80">
                  {forfeitPending && !isOnCooldown
                    ? "Синхронизация результата с сервером..."
                    : `Следующий вопрос откроется автоматически через ${cooldownRemainingSec} с.`}
                </div>
              </div>
            </div>
            {isOnCooldown && (
              <span className="font-mono font-extrabold text-lg text-red-200 tabular-nums shrink-0 px-2.5 py-1 rounded-lg bg-red-950/60 border border-red-500/40">
                {cooldownRemainingSec}с
              </span>
            )}
          </div>
        )}

        {/* Question text & 4 answer buttons (protected from copying) */}
        <div
          className="p-4 sm:p-6 overflow-y-auto space-y-5 select-none"
          style={{
            userSelect: "none",
            WebkitUserSelect: "none",
            WebkitTouchCallout: "none",
          }}
          onContextMenu={preventCopyEvent}
          onCopy={preventCopyEvent}
          onCut={preventCopyEvent}
          onDragStart={preventCopyEvent}
        >
          {hideQuestionForCooldown ? (
            <div className="py-10 text-center space-y-2">
              <div className="text-3xl font-mono font-extrabold text-amber-300 tabular-nums">
                {cooldownRemainingSec}с
              </div>
              <p className="text-sm text-slate-300 font-medium">
                {cooldownReason === "left_page"
                  ? "Вы покинули страницу — ответ засчитан как неверный"
                  : cooldownReason === "leave"
                  ? "Ожидайте окончания штрафной паузы за выход из вопроса"
                  : "Ожидайте окончания штрафной паузы после ошибки"}
              </p>
              <p className="text-xs text-slate-500">
                Вопрос появится автоматически, и отсчёт 30 секунд начнётся сразу после паузы.
              </p>
            </div>
          ) : (
            <>
              <p className="text-base sm:text-lg font-semibold text-white leading-relaxed">
                {question.text}
              </p>

              <div className="grid grid-cols-1 gap-2.5">
                {options.map((optionText, idx) => {
                  const isPicked = !isOnCooldown && !forfeitPending && selectedIndex === idx;
                  const disabled =
                    isOnCooldown || forfeitPending || submitting || selectedIndex !== null;
                  return (
                    <button
                      key={`${displayPayload.attempt_id || attemptId}-${idx}`}
                      type="button"
                      disabled={disabled}
                      onClick={() => handleOptionClick(idx)}
                      onContextMenu={preventCopyEvent}
                      onCopy={preventCopyEvent}
                      onCut={preventCopyEvent}
                      onDragStart={preventCopyEvent}
                      className={`w-full text-left flex items-center gap-3 rounded-2xl border px-4 py-3.5 text-sm sm:text-base font-medium transition active:scale-[0.99] select-none ${
                        isPicked
                          ? "bg-sky-500/20 border-sky-400 text-white"
                          : isOnCooldown || forfeitPending
                          ? "bg-slate-950/50 border-slate-800 text-slate-500 cursor-not-allowed opacity-60"
                          : "bg-slate-950/70 hover:bg-slate-800/90 border-slate-700/80 hover:border-slate-500 text-slate-100 disabled:opacity-60"
                      }`}
                    >
                      <span
                        className={`w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold shrink-0 ${
                          isPicked
                            ? "bg-sky-400 text-slate-950"
                            : "bg-slate-800 text-slate-300 border border-slate-700"
                        }`}
                      >
                        {OPTION_LETTERS[idx] || idx + 1}
                      </span>
                      <span className="leading-snug">{optionText}</span>
                    </button>
                  );
                })}
              </div>
            </>
          )}
        </div>

        <div className="px-4 sm:px-6 py-3 bg-slate-950/60 border-t border-slate-800 flex items-center justify-between gap-2 text-xs text-slate-500">
          <span className={isOwnRegion && !isOnCooldown ? "text-emerald-400/90" : ""}>
            {isOnCooldown
              ? `Кулдаун не сбрасывается при закрытии (${cooldownRemainingSec} с)`
              : isOwnRegion
              ? "Выход из своего региона — без штрафа"
              : `Выход из вопроса — пауза ${cooldownTotalSeconds} с (шкала не меняется)`}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 font-medium transition shrink-0"
          >
            Выйти из региона
          </button>
        </div>
      </div>
    </div>
  );
}
