import React, { useEffect } from "react";
import { HelpCircle, X } from "lucide-react";

export default function HelpModal({ isOpen = false, onClose }) {
  useEffect(() => {
    if (!isOpen) return undefined;

    const handleKeyDown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        if (typeof onClose === "function") {
          onClose();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) {
    return null;
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="help-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && typeof onClose === "function") {
          onClose();
        }
      }}
      className="fixed inset-0 z-[60] flex items-end sm:items-center justify-center bg-slate-950/80 backdrop-blur-sm p-0 sm:p-4"
    >
      <div className="w-full sm:max-w-lg bg-slate-900 border-t sm:border border-slate-700/90 rounded-t-3xl sm:rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="px-4 sm:px-6 py-4 bg-slate-950/75 border-b border-slate-800 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-xl bg-sky-500/15 border border-sky-500/35 flex items-center justify-center text-sky-400 shrink-0">
              <HelpCircle className="w-4 h-4" />
            </div>
            <h2
              id="help-modal-title"
              className="text-base sm:text-lg font-extrabold text-white leading-snug"
            >
              Как играть в «Гонку за регионами»
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть подсказки"
            className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white transition shrink-0"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Rules content */}
        <div className="p-4 sm:p-6 overflow-y-auto space-y-3.5 text-sm text-slate-200 leading-relaxed">
          <p>
            <strong className="text-white">Цель игры:</strong> захватить больше регионов России, чем
            соперники, за отведённое время.
          </p>

          <p>
            <strong className="text-white">Куда можно идти:</strong> атаковать можно только регионы,{" "}
            <strong className="text-sky-300">граничащие</strong> с уже захваченной территорией вашей
            команды, либо заходить в <strong className="text-emerald-300">свои</strong> регионы для
            защиты.
          </p>

          <p>
            <strong className="text-white">Захват региона:</strong> отвечайте на вопросы по
            выбранному субъекту. Каждый верный ответ двигает{" "}
            <strong className="text-white">шкалу контроля</strong> в сторону вашей команды. Как
            только шкала заполнится — регион ваш.
          </p>

          <div>
            <p className="font-bold text-white mb-1">Ошибки и дуэли:</p>
            <ul className="list-disc pl-5 space-y-1 text-slate-300">
              <li>
                Если в регионе нет соперника — неверный ответ{" "}
                <strong className="text-white">не даёт</strong> очков другой команде, шкала не
                меняется.
              </li>
              <li>
                Если в одном регионе встретились игроки разных команд, начинается{" "}
                <strong className="text-amber-300">дуэль</strong> — здесь ошибка уже идёт в пользу
                соперника.
              </li>
            </ul>
          </div>

          <div>
            <p className="font-bold text-white mb-1">Выход из региона:</p>
            <ul className="list-disc pl-5 space-y-1 text-slate-300">
              <li>
                Из <strong className="text-emerald-300">своего</strong> региона можно выйти в любой
                момент <strong className="text-emerald-300">без штрафа</strong>.
              </li>
              <li>
                За досрочный выход из нейтрального или чужого региона даётся временный штраф
                (кулдаун).
              </li>
            </ul>
          </div>

          <p>
            <strong className="text-amber-300">Блиц «Калининград»:</strong> в ходе игры может
            запуститься 60-секундный блиц за Калининград — в нём участвуют все команды одновременно,
            и каждый верный ответ приближает победу в событии.
          </p>

          <p>
            <strong className="text-red-300">Честная игра:</strong> если свернуть браузер или
            переключиться на другую вкладку/приложение, пока открыт вопрос, ответ{" "}
            <strong className="text-white">сразу засчитается как неверный</strong>.
          </p>
        </div>

        {/* Footer */}
        <div className="px-4 sm:px-6 py-3 bg-slate-950/60 border-t border-slate-800 flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 font-bold text-sm transition"
          >
            Понятно
          </button>
        </div>
      </div>
    </div>
  );
}
