import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Flame, HelpCircle, Trophy, X } from "lucide-react";
import CountdownTimer from "./CountdownTimer.jsx";
import { computeServerOffsetMs, getRemainingSeconds } from "../lib/format.js";

const OPTION_LETTERS = ["A", "B", "C", "D"];
const BLITZ_DURATION_SECONDS = 60;
const FALLBACK_COOLDOWN_SECONDS = 10;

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

export default function KaliningradModal({
  isOpen = false,
  questionPayload = null,
  heldQuestion = null,
  endsAt = null,
  serverTime = null,
  serverOffsetMs = null,
  cooldownUntil = null,
  cooldownDuration = null,
  cooldownReason = null,
  ownTeamScore = 0,
  teamName = "",
  teamColor = "#F59E0B",
  submitting = false,
  forfeitPending = false,
  onCooldownEnd,
  onOpenHelp,
  onAnswer,
  onClose,
}) {
  const [selectedIndex, setSelectedIndex] = useState(null);
  const [blitzRemainingSec, setBlitzRemainingSec] = useState(() =>
    endsAt
      ? getRemainingSeconds(
          endsAt,
          typeof serverOffsetMs === "number" && Number.isFinite(serverOffsetMs)
            ? serverOffsetMs
            : computeServerOffsetMs(serverTime)
        )
      : 0
  );
  const [cooldownRemainingSec, setCooldownRemainingSec] = useState(0);
  const cooldownNotifiedRef = useRef(null);

  const attemptId = questionPayload?.attempt_id || null;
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

  const effectiveOffsetMs = useMemo(() => {
    if (typeof serverOffsetMs === "number" && Number.isFinite(serverOffsetMs)) {
      return serverOffsetMs;
    }
    return computeServerOffsetMs(serverTime || questionPayload?.server_time);
  }, [serverOffsetMs, serverTime, questionPayload?.server_time]);

  // Reset picked option when next question arrives
  useEffect(() => {
    setSelectedIndex(null);
  }, [attemptId]);

  useEffect(() => {
    if (!submitting && cooldownRemainingSec === 0) {
      setSelectedIndex(null);
    }
  }, [submitting, cooldownRemainingSec]);

  // Global blitz progress bar + persistent cooldown countdown synced strictly to serverOffsetMs
  useEffect(() => {
    if (!isOpen) return undefined;

    const update = () => {
      if (endsAt) {
        setBlitzRemainingSec(getRemainingSeconds(endsAt, effectiveOffsetMs));
      } else {
        setBlitzRemainingSec(0);
      }

      const cdSec = effectiveCooldownUntil
        ? getRemainingSeconds(effectiveCooldownUntil, effectiveOffsetMs)
        : 0;
      setCooldownRemainingSec(cdSec);

      if (
        cdSec === 0 &&
        effectiveCooldownUntil &&
        cooldownNotifiedRef.current !== effectiveCooldownUntil
      ) {
        cooldownNotifiedRef.current = effectiveCooldownUntil;
        if (typeof onCooldownEnd === "function") {
          onCooldownEnd();
        }
      }
    };

    update();
    const id = window.setInterval(update, 200);
    return () => window.clearInterval(id);
  }, [isOpen, endsAt, effectiveCooldownUntil, effectiveOffsetMs, onCooldownEnd]);

  // Intercept Ctrl+C / Cmd+C / Ctrl+X / Cmd+X / Ctrl+A (including Russian keyboard layout via e.code)
  useEffect(() => {
    if (!isOpen) return undefined;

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
  }, [isOpen]);

  if (!isOpen) {
    return null;
  }

  const isOnCooldown = cooldownRemainingSec > 0;
  const displayPayload = isOnCooldown && heldQuestion?.question ? heldQuestion : questionPayload;
  const hideQuestionForCooldown = isOnCooldown && !heldQuestion?.question;

  const question = displayPayload?.question || null;
  const regionName = questionPayload?.region_name || "Калининградская область";
  const options = Array.isArray(question?.options) ? question.options.slice(0, 4) : [];
  const progressPct = Math.max(
    0,
    Math.min(100, (blitzRemainingSec / BLITZ_DURATION_SECONDS) * 100)
  );
  const isUrgent = blitzRemainingSec <= 10;

  const handleOptionClick = (idx) => {
    if (isOnCooldown || submitting || forfeitPending || selectedIndex !== null || !attemptId) return;
    setSelectedIndex(idx);
    if (typeof onAnswer === "function") {
      onAnswer(attemptId, idx);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-slate-950/90 backdrop-blur-sm p-0 sm:p-4 select-none"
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
      <div className="w-full sm:max-w-xl bg-slate-900 border-t sm:border border-amber-500/40 rounded-t-3xl sm:rounded-2xl shadow-2xl shadow-amber-950/30 overflow-hidden flex flex-col max-h-[94vh]">
        {/* Header: Region Name + Global Blitz Timer + Own Team Score */}
        <div className="px-4 sm:px-6 pt-4 pb-3 bg-gradient-to-r from-amber-500/15 via-slate-950 to-slate-950 border-b border-amber-500/25">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-amber-400">
                <Flame className="w-3.5 h-3.5" />
                <span>Блиц-ивент · 60 секунд</span>
              </div>
              <h2 className="mt-0.5 text-lg sm:text-xl font-extrabold text-white leading-snug truncate">
                {regionName}
              </h2>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <CountdownTimer
                endsAt={endsAt}
                serverTime={serverTime}
                serverOffsetMs={effectiveOffsetMs}
                urgentThreshold={10}
                size="md"
                className={
                  isUrgent
                    ? ""
                    : "!bg-amber-500/15 !border-amber-400/40 !text-amber-200"
                }
              />

              {typeof onOpenHelp === "function" && (
                <button
                  type="button"
                  onClick={onOpenHelp}
                  aria-label="Подсказки"
                  title="Подсказки"
                  className="p-2 rounded-xl bg-slate-800/90 hover:bg-slate-700 text-sky-300 hover:text-sky-200 transition"
                >
                  <HelpCircle className="w-5 h-5" />
                </button>
              )}

              {typeof onClose === "function" && (
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Свернуть окно блица"
                  className="p-2 rounded-xl bg-slate-800/90 hover:bg-slate-700 text-slate-300 hover:text-white transition"
                >
                  <X className="w-5 h-5" />
                </button>
              )}
            </div>
          </div>

          {/* Own team score ONLY — never show other teams or leaderboard */}
          <div className="mt-3 flex items-center justify-between gap-2 rounded-xl bg-slate-950/80 border border-slate-800 px-3.5 py-2">
            <div className="flex items-center gap-2 min-w-0">
              <span
                className="w-3 h-3 rounded-full shrink-0"
                style={{ backgroundColor: teamColor || "#F59E0B" }}
              />
              <span className="text-xs sm:text-sm font-medium text-slate-300 truncate">
                {teamName ? `Счёт команды «${teamName}»` : "Счёт вашей команды"}
              </span>
            </div>
            <div className="inline-flex items-center gap-1.5 text-amber-300 font-mono font-extrabold text-lg tabular-nums shrink-0">
              <Trophy className="w-4 h-4" />
              <span>{ownTeamScore}</span>
            </div>
          </div>

          {/* Global blitz progress bar */}
          <div className="mt-3 h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
            <div
              className={`h-full transition-all duration-300 ${
                isUrgent ? "bg-red-500" : "bg-amber-400"
              }`}
              style={{ width: `${progressPct}%` }}
            />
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
                    : "Неверный ответ — штрафная пауза"}
                </div>
                <div className="text-xs text-red-200/80">
                  {forfeitPending && !isOnCooldown
                    ? "Синхронизация результата с сервером..."
                    : `Следующий вопрос откроется через ${cooldownRemainingSec} с.`}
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

        {/* Question body */}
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
                  : "Ожидайте окончания штрафной паузы после ошибки"}
              </p>
              <p className="text-xs text-slate-500">
                Следующий вопрос блица появится автоматически.
              </p>
            </div>
          ) : !question ? (
            <div className="py-10 text-center text-sm text-slate-400">
              Загрузка вопроса блица...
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
                      key={`${displayPayload?.attempt_id || attemptId}-${idx}`}
                      type="button"
                      disabled={disabled}
                      onClick={() => handleOptionClick(idx)}
                      onContextMenu={preventCopyEvent}
                      onCopy={preventCopyEvent}
                      onCut={preventCopyEvent}
                      onDragStart={preventCopyEvent}
                      className={`w-full text-left flex items-center gap-3 rounded-2xl border px-4 py-3.5 text-sm sm:text-base font-medium transition active:scale-[0.99] select-none ${
                        isPicked
                          ? "bg-amber-500/20 border-amber-400 text-white"
                          : isOnCooldown || forfeitPending
                          ? "bg-slate-950/50 border-slate-800 text-slate-500 cursor-not-allowed opacity-60"
                          : "bg-slate-950/70 hover:bg-slate-800/90 border-slate-700/80 hover:border-amber-400/50 text-slate-100 disabled:opacity-60"
                      }`}
                    >
                      <span
                        className={`w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold shrink-0 ${
                          isPicked
                            ? "bg-amber-400 text-slate-950"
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

        <div className="px-4 sm:px-6 py-3 bg-slate-950/60 border-t border-slate-800 text-xs text-slate-400 flex items-center justify-between">
          <span>Счёт соперников скрыт до окончания блица</span>
          <span className="text-amber-300 font-semibold">
            {isOnCooldown
              ? `Пауза ${cooldownRemainingSec} с`
              : `Пауза при ошибке: ${cooldownTotalSeconds} с`}
          </span>
        </div>
      </div>
    </div>
  );
}
