import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Map, ShieldCheck, Users } from "lucide-react";
import { getRoom } from "../lib/api.js";

export default function HomePage() {
  const navigate = useNavigate();
  const [roomCode, setRoomCode] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const code = roomCode.trim().toUpperCase();
    if (!code) {
      setError("Введите код комнаты");
      return;
    }

    setError("");
    setLoading(true);
    try {
      await getRoom(code);
      navigate(`/room/${encodeURIComponent(code)}`);
    } catch (err) {
      setError(err?.message || "Комната не найдена. Проверьте код.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col justify-between relative overflow-hidden">
      {/* Subtle decorative glow */}
      <div
        className="pointer-events-none absolute -top-32 left-1/2 -translate-x-1/2 w-[560px] h-[320px] rounded-full opacity-20 blur-3xl"
        style={{
          background:
            "linear-gradient(90deg, rgba(255,255,255,0.45) 0%, rgba(59,130,246,0.6) 50%, rgba(239,68,68,0.6) 100%)",
        }}
      />

      <header className="relative z-10 w-full max-w-5xl mx-auto px-4 sm:px-6 pt-6 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-slate-900 border border-slate-800 flex items-center justify-center text-sky-400">
            <Map className="w-5 h-5" />
          </div>
          <span className="font-semibold tracking-tight text-sm sm:text-base text-slate-200">
            Гонка за регионами
          </span>
        </div>

        <Link
          to="/admin"
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-sm font-medium bg-slate-900/90 hover:bg-slate-800 border border-slate-800 text-slate-200 transition"
        >
          <ShieldCheck className="w-4 h-4 text-sky-400" />
          <span>Админ-панель</span>
        </Link>
      </header>

      <main className="relative z-10 flex-1 flex items-center justify-center px-4 py-10">
        <div className="w-full max-w-md">
          <div className="text-center mb-8">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-slate-900 border border-slate-800 text-xs font-medium text-slate-300 mb-4">
              <span className="w-2 h-2 rounded-full bg-white" />
              <span className="w-2 h-2 rounded-full bg-blue-500" />
              <span className="w-2 h-2 rounded-full bg-red-500" />
              <span className="ml-1">Интерактивная командная викторина</span>
            </div>

            <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-white">
              Гонка за регионами
            </h1>
            <p className="mt-2.5 text-sm sm:text-base text-slate-400">
              Введите код комнаты от ведущего или отсканируйте QR-код на экране, чтобы присоединиться к игре.
            </p>
          </div>

          <div className="bg-slate-900/80 backdrop-blur border border-slate-800 rounded-2xl p-6 shadow-2xl shadow-black/40">
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label
                  htmlFor="room-code-input"
                  className="block text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2"
                >
                  Код комнаты
                </label>
                <input
                  id="room-code-input"
                  type="text"
                  inputMode="text"
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  maxLength={12}
                  value={roomCode}
                  onChange={(e) => {
                    setRoomCode(e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""));
                    if (error) setError("");
                  }}
                  placeholder="Например: A7K9P2"
                  className="w-full rounded-xl bg-slate-950 border border-slate-700 px-4 py-3.5 text-center text-xl font-mono font-bold tracking-[0.2em] text-white placeholder:text-slate-600 placeholder:tracking-normal placeholder:font-sans placeholder:text-base focus:outline-none focus:ring-2 focus:ring-sky-500 focus:border-sky-500 transition"
                />
              </div>

              {error && (
                <div
                  role="alert"
                  className="rounded-xl bg-red-500/10 border border-red-500/30 px-3.5 py-2.5 text-sm text-red-300"
                >
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-60 disabled:cursor-not-allowed text-slate-950 font-bold py-3.5 px-4 text-base transition"
              >
                <Users className="w-5 h-5" />
                <span>{loading ? "Подключение..." : "Войти в комнату"}</span>
                <ArrowRight className="w-4 h-4" />
              </button>
            </form>

            <div className="mt-5 pt-5 border-t border-slate-800/80 flex items-center justify-between text-xs text-slate-400">
              <span>Вы ведущий мероприятия?</span>
              <Link
                to="/admin"
                className="text-sky-400 hover:text-sky-300 font-semibold transition"
              >
                Перейти в /admin →
              </Link>
            </div>
          </div>
        </div>
      </main>

      <footer className="relative z-10 py-4 text-center text-xs text-slate-600">
        «Гонка за регионами»
      </footer>
    </div>
  );
}
