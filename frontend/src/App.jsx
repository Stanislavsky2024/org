import React from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import russiaMapData from "./data/russiaMapData.json";

function PlaceholderPage({ title, subtitle }) {
  return (
    <div className="min-h-screen flex flex-col items-center justify-center p-6 text-center bg-slate-950 text-slate-100">
      <h1 className="text-2xl font-bold tracking-tight mb-2">{title}</h1>
      <p className="text-slate-400 text-sm max-w-md">{subtitle}</p>
      <p className="text-xs text-slate-500 mt-4">
        Карта загружена: {russiaMapData.regions_count} субъектов РФ ({russiaMapData.viewBox})
      </p>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route
        path="/"
        element={
          <PlaceholderPage
            title="Битва за регионы: Культурный десант"
            subtitle="Базовый каркас проекта готов. Страницы админки, игрока и проектора будут подключены на следующем этапе."
          />
        }
      />
      <Route
        path="/admin"
        element={<PlaceholderPage title="Админ-панель" subtitle="Маршрут /admin зарезервирован." />}
      />
      <Route
        path="/room/:roomCode"
        element={<PlaceholderPage title="Экран игрока" subtitle="Маршрут /room/:roomCode зарезервирован." />}
      />
      <Route
        path="/projector/:roomCode"
        element={<PlaceholderPage title="Режим проектора" subtitle="Маршрут /projector/:roomCode зарезервирован." />}
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
