const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/+$/, "");

export const ADMIN_TOKEN_STORAGE_KEY = "cd_admin_token";

export function getPlayerTokenStorageKey(roomCode) {
  return `cd_player_token_${String(roomCode || "").trim().toUpperCase()}`;
}

export function getStoredAdminToken() {
  try {
    return localStorage.getItem(ADMIN_TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function setStoredAdminToken(token) {
  try {
    if (token) {
      localStorage.setItem(ADMIN_TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(ADMIN_TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function getStoredPlayerToken(roomCode) {
  try {
    return localStorage.getItem(getPlayerTokenStorageKey(roomCode)) || "";
  } catch {
    return "";
  }
}

export function setStoredPlayerToken(roomCode, token) {
  try {
    const key = getPlayerTokenStorageKey(roomCode);
    if (token) {
      localStorage.setItem(key, token);
    } else {
      localStorage.removeItem(key);
    }
  } catch {
    // ignore storage errors
  }
}

export class ApiError extends Error {
  constructor(message, { status = 0, code = "UNKNOWN_ERROR", data = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

export async function apiRequest(
  path,
  { method = "GET", body, adminToken, playerToken, headers = {}, signal } = {}
) {
  const url = `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
  const reqHeaders = {
    Accept: "application/json",
    ...headers,
  };

  if (body !== undefined) {
    reqHeaders["Content-Type"] = "application/json";
  }
  if (adminToken) {
    reqHeaders.Authorization = `Bearer ${adminToken}`;
  }
  if (playerToken) {
    reqHeaders["X-Player-Token"] = playerToken;
  }

  let response;
  try {
    response = await fetch(url, {
      method,
      headers: reqHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw err;
    }
    throw new ApiError("Не удалось подключиться к серверу. Проверьте соединение.", {
      status: 0,
      code: "NETWORK_ERROR",
    });
  }

  let data = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  }

  if (!response.ok) {
    const code = data?.error || `HTTP_${response.status}`;
    const message =
      data?.message ||
      (response.status === 401
        ? "Требуется авторизация"
        : response.status === 404
        ? "Ресурс не найден"
        : `Ошибка сервера (${response.status})`);
    throw new ApiError(message, { status: response.status, code, data });
  }

  return data;
}

function encodeCode(code) {
  return encodeURIComponent(String(code || "").trim().toUpperCase());
}

// --- Public & Service endpoints ---

export function getHealth(options) {
  return apiRequest("/health", options);
}

export function getRegions(options) {
  return apiRequest("/regions", options);
}

export function getRoom(code, options) {
  return apiRequest(`/rooms/${encodeCode(code)}`, options);
}

export function joinRoom(code, { first_name, last_name }, options = {}) {
  return apiRequest(`/rooms/${encodeCode(code)}/join`, {
    ...options,
    method: "POST",
    body: { first_name, last_name },
  });
}

export function getMe(code, playerToken, options = {}) {
  return apiRequest(`/rooms/${encodeCode(code)}/me`, {
    ...options,
    method: "GET",
    playerToken,
  });
}

// --- Admin endpoints ---

export function adminLogin(password, options = {}) {
  return apiRequest("/admin/login", {
    ...options,
    method: "POST",
    body: { password },
  });
}

export function getAdminRooms(adminToken, options = {}) {
  return apiRequest("/admin/rooms", {
    ...options,
    method: "GET",
    adminToken,
  });
}

export function createAdminRoom(
  adminToken,
  { team_count, max_players_per_team, scale_length, duration_minutes },
  options = {}
) {
  return apiRequest("/admin/rooms", {
    ...options,
    method: "POST",
    adminToken,
    body: {
      team_count,
      max_players_per_team,
      scale_length,
      duration_minutes,
    },
  });
}

export function getAdminRoom(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}`, {
    ...options,
    method: "GET",
    adminToken,
  });
}

export function deleteAdminRoom(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}`, {
    ...options,
    method: "DELETE",
    adminToken,
  });
}

export function kickAdminPlayer(adminToken, code, playerId, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}/players/${encodeURIComponent(playerId)}/kick`, {
    ...options,
    method: "POST",
    adminToken,
  });
}

export function startSelection(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}/start-selection`, {
    ...options,
    method: "POST",
    adminToken,
  });
}

export function startGame(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}/start-game`, {
    ...options,
    method: "POST",
    adminToken,
  });
}

export function startKaliningrad(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}/start-kaliningrad`, {
    ...options,
    method: "POST",
    adminToken,
  });
}

export function finishGame(adminToken, code, options = {}) {
  return apiRequest(`/admin/rooms/${encodeCode(code)}/finish`, {
    ...options,
    method: "POST",
    adminToken,
  });
}

export const api = {
  request: apiRequest,
  getHealth,
  getRegions,
  getRoom,
  joinRoom,
  getMe,
  adminLogin,
  getAdminRooms,
  createAdminRoom,
  getAdminRoom,
  deleteAdminRoom,
  kickAdminPlayer,
  startSelection,
  startGame,
  startKaliningrad,
  finishGame,
};

export default api;
