import { io } from "socket.io-client";

const SOCKET_URL = import.meta.env.VITE_SOCKET_URL || undefined;

/**
 * Создаёт экземпляр socket.io-client с автореконнектом.
 */
export function createSocket(options = {}) {
  const {
    autoConnect = true,
    reconnection = true,
    reconnectionAttempts = Infinity,
    reconnectionDelay = 1000,
    reconnectionDelayMax = 5000,
    timeout = 10000,
    ...rest
  } = options;

  return io(SOCKET_URL, {
    path: "/socket.io",
    transports: ["websocket", "polling"],
    autoConnect,
    reconnection,
    reconnectionAttempts,
    reconnectionDelay,
    reconnectionDelayMax,
    timeout,
    ...rest,
  });
}

/**
 * Создаёт сокет, привязанный к комнате, и автоматически отправляет `room:join`
 * при первичном подключении и каждом автореконнекте.
 */
export function createRoomSocket({
  roomCode,
  role = "player",
  playerToken = null,
  adminToken = null,
  autoConnect = true,
  socketOptions = {},
} = {}) {
  const normalizedCode = String(roomCode || "").trim().toUpperCase();
  const socket = createSocket({ autoConnect, ...socketOptions });

  const joinPayload = () => ({
    room_code: normalizedCode,
    role,
    player_token: playerToken || null,
    admin_token: adminToken || null,
  });

  const handleConnect = () => {
    if (normalizedCode) {
      socket.emit("room:join", joinPayload());
    }
  };

  socket.on("connect", handleConnect);

  return socket;
}

export default createRoomSocket;
