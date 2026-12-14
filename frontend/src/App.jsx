import React from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import HomePage from "./pages/HomePage.jsx";
import AdminPage from "./pages/AdminPage.jsx";
import PlayerRoomPage from "./pages/PlayerRoomPage.jsx";
import ProjectorPage from "./pages/ProjectorPage.jsx";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/admin" element={<AdminPage />} />
      <Route path="/room/:roomCode" element={<PlayerRoomPage />} />
      <Route path="/projector/:roomCode" element={<ProjectorPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
