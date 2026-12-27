# network.py — Socket.IO клиент/сервер с переподключением
import struct
import sys
import threading
import time
import socket
import socketio


# === Параметры сети ===
BROADCAST_PORT = 5556
GAME_PORT = 5555
DISCOVERY_INTERVAL = 1.0

# Unicast-зондирование (работает и через виртуальные LAN типа
# Radmin VPN / ZeroTier, где broadcast может не ходить).
PROBE_INTERVAL = 2.0
PROBE_PACKET = b"PONG_DISCOVER_PROBE:botyarapong"

# Таймауты
PING_INTERVAL = 3.0           # Пинг каждые 3 сек
PING_TIMEOUT = 5.0            # Если нет пинга 5 сек — считаем разрыв
RECONNECT_WINDOW = 15.0       # Окно переподключения (сек)
RECONNECT_ATTEMPT_INTERVAL = 2.0  # Клиент пробует каждые 2 сек


def broadcast_address(ip, netmask=None):
    """Directed broadcast-адрес для интерфейса.

    С настоящей маской: 10.147.20.5/255.255.0.0 -> 10.147.255.255.
    Без маски считаем подсеть /24: 192.168.1.50 -> 192.168.1.255.
    """
    try:
        ip_parts = [int(p) for p in str(ip).split(".")]
        if len(ip_parts) != 4:
            return None
        if netmask:
            mask_parts = [int(p) for p in str(netmask).split(".")]
            if len(mask_parts) != 4:
                return None
            return ".".join(
                str(ip_parts[i] | (~mask_parts[i] & 0xFF))
                for i in range(4))
        return ".".join(str(p) for p in ip_parts[:3]) + ".255"
    except (TypeError, ValueError):
        return None


def _interfaces_fallback():
    """Запасной вариант без платформенных API: IP имени хоста +
    основной исходящий IP (UDP-"connect" без отправки пакетов)."""
    ips = []
    try:
        infos = socket.getaddrinfo(
            socket.gethostname(), None, socket.AF_INET)
        for info in infos:
            if info and info[4]:
                ips.append(str(info[4][0]))
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            ips.append(str(probe.getsockname()[0]))
        except OSError:
            pass
        finally:
            probe.close()
    except OSError:
        pass
    return [(ip, None) for ip in ips]


def _interfaces_windows():
    """Все IPv4-интерфейсы (включая Radmin/ZeroTier/Hamachi-адаптеры)
    через WSAIoctl(SIO_GET_INTERFACE_LIST). Плоский буфер структур
    INTERFACE_INFO (52 байта: flags, address, broadcast, netmask) —
    без указателей, парсинг безопасен. Любая проблема -> []."""
    import ctypes

    ws2 = ctypes.windll.ws2_32
    iface_size = 52
    buf = ctypes.create_string_buffer(iface_size * 64)
    bytes_out = ctypes.c_ulong(0)
    ws2.WSAIoctl.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    ws2.WSAIoctl.restype = ctypes.c_int
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        result = ws2.WSAIoctl(
            ctypes.c_void_p(sock.fileno()), 0x4004747F, None, 0,
            buf, len(buf), ctypes.byref(bytes_out), None, None)
        if result != 0:
            return []
        raw = buf.raw[:bytes_out.value]
        interfaces = []
        for off in range(0, len(raw) - iface_size + 1, iface_size):
            family = struct.unpack_from("<H", raw, off + 4)[0]
            if family != socket.AF_INET:
                continue
            ip = socket.inet_ntoa(raw[off + 8:off + 12])
            mask = socket.inet_ntoa(raw[off + 40:off + 44])
            interfaces.append((ip, mask))
        return interfaces
    finally:
        sock.close()


_LIBC_HANDLE = None
_LIBC_TRIED = False


def _load_libc():
    """ctypes.util.find_library запускает внешние процессы (ldconfig/gcc)
    и потому дорог: грузим libc один раз на процесс и кэшируем хэндл.
    Без кэша каждое перечисление интерфейсов стоило сотни миллисекунд
    и более под нагрузкой (coverage, медленный раннер)."""
    global _LIBC_HANDLE, _LIBC_TRIED
    if not _LIBC_TRIED:
        _LIBC_TRIED = True
        try:
            import ctypes
            import ctypes.util
            libname = ctypes.util.find_library("c") or "libc.so.6"
            _LIBC_HANDLE = ctypes.CDLL(libname, use_errno=True)
        except Exception:
            _LIBC_HANDLE = None
    return _LIBC_HANDLE


def _interfaces_posix():
    """Все IPv4-интерфейсы через libc getifaddrs (Linux/macOS/BSD).
    Смещение полей ifaddrs одинаково на этих платформах:
    ifa_next=0, ifa_flags=16, ifa_addr=24, ifa_netmask=32."""
    import ctypes

    libc = _load_libc()
    if libc is None:
        return []
    head = ctypes.c_void_p()

    def _ptr_at(base, offset):
        target = ctypes.cast(base + offset,
                             ctypes.POINTER(ctypes.c_void_p))
        return target[0]

    def _ipv4_at(sockaddr_ptr):
        if not sockaddr_ptr:
            return None
        family = ctypes.string_at(sockaddr_ptr, 2)
        if struct.unpack("<H", family)[0] != socket.AF_INET:
            return None
        return socket.inet_ntoa(ctypes.string_at(sockaddr_ptr + 4, 4))

    if libc.getifaddrs(ctypes.byref(head)) != 0:
        return []
    interfaces = []
    try:
        ptr = head.value
        for _ in range(64):
            if not ptr:
                break
            ip = _ipv4_at(_ptr_at(ptr, 24))
            if ip:
                interfaces.append((ip, _ipv4_at(_ptr_at(ptr, 32))))
            ptr = _ptr_at(ptr, 0)
    finally:
        libc.freeifaddrs(head)
    return interfaces


def local_ipv4_interfaces():
    """Список (ip, netmask|None) всех локальных IPv4-интерфейсов,
    включая виртуальные адаптеры VPN (Radmin VPN, ZeroTier, Hamachi).

    Обычный getaddrinfo(hostname) на Windows видит только физический
    интерфейс — из-за этого поиск не уходил в виртуальную сеть.
    """
    candidates = []
    if sys.platform.startswith("win"):
        candidates = (_interfaces_windows,)
    elif sys.platform.startswith(("linux", "darwin")) or \
            sys.platform.startswith("freebsd"):
        candidates = (_interfaces_posix,)
    for fn in candidates:
        try:
            result = fn()
        except Exception:
            result = []
        if result:
            break
    else:
        result = []
    if not result:
        result = _interfaces_fallback()

    seen = set()
    interfaces = []
    for ip, mask in result:
        if ip and ip not in seen:
            seen.add(ip)
            interfaces.append((ip, mask))
    return interfaces


def directed_broadcast_targets():
    """Адреса broadcast-рассылки: глобальный + направленные по каждому
    локальному интерфейсу с его настоящей маской (например
    10.147.255.255 для ZeroTier-подсети /16, 192.168.1.255 для LAN).

    Один лишь 255.255.255.255 система может отправить не через ту сетевую
    карту (VPN, виртуальные адаптеры, несколько интерфейсов) — тогда
    обнаружение молча не работает. Направленный broadcast ОС маршрутизирует
    через соответствующий интерфейс, включая виртуальный.
    """
    targets = {"<broadcast>"}
    for ip, mask in local_ipv4_interfaces():
        if ip.startswith("127."):
            continue
        addr = broadcast_address(ip, mask)
        if addr:
            targets.add(addr)
    return targets


def _probe_targets(interfaces):
    """Куда слать unicast-зонды обнаружения: directed broadcast каждой
    подсети + каждый адрес из «своей» /24 каждого интерфейса.

    Именно unicast доходит через Radmin VPN / ZeroTier, даже когда
    broadcast туннель не пропускает. Для подсетей шире /24 хостов
    добивает directed broadcast (если виртуальный LAN его форвардит),
    а /24 сканируется целиком.
    """
    targets = set()
    for ip, mask in interfaces:
        addr = broadcast_address(ip, mask)
        if addr:
            targets.add(addr)
        parts = str(ip).split(".")
        if len(parts) != 4:
            continue
        prefix = ".".join(parts[:3])
        for last in range(1, 255):
            candidate = f"{prefix}.{last}"
            if candidate != ip:
                targets.add(candidate)
    return targets


class ServerDiscovery:
    """UDP-обнаружение серверов в локальной сети"""

    def __init__(self):
        self.servers = {}
        self.running = False
        self._thread = None
        self._probe_thread = None
        self.last_error = None
        self._lock = threading.Lock()
        self._sock = None
        self._stop_event = threading.Event()
        self._bound_event = threading.Event()

    def start_listening(self):
        """Запустить слушатель. Идемпотентно: второй запуск — no-op."""
        if self._thread is not None and self._thread.is_alive():
            return True
        self.last_error = None
        self._stop_event.clear()
        self._bound_event.clear()
        self.running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        self._probe_thread = threading.Thread(
            target=self._probe_loop, daemon=True)
        self._probe_thread.start()
        return True

    def stop(self):
        self.running = False
        self._stop_event.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        current = threading.current_thread()
        for thread in (self._thread, self._probe_thread):
            if (thread is not None and thread.is_alive()
                    and thread is not current):
                thread.join(timeout=2.0)

    def _probe_loop(self):
        """Unicast-зондирование в ОТДЕЛЬНОМ потоке, но с того же сокета,
        что и слушатель (ответы приходят именно на него — порт 5556).

        Раньше зонды слались прямо из цикла прослушивания: перечисление
        интерфейсов + рассылка по сотням адресов держали поток дольше
        окна join() в stop(), и поток не завершался после остановки.
        """
        while not self._stop_event.is_set():
            sock = self._sock
            if (sock is not None and self.running
                    and self._bound_event.is_set()):
                self._send_probes(sock)
            self._stop_event.wait(PROBE_INTERVAL)

    def _listen_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock = sock
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(('', BROADCAST_PORT))
            except OSError as e:
                # Раньше ошибка молча терялась: поток умирал, а меню
                # вечно показывало «Поиск...». Теперь ошибка видна снаружи.
                self.last_error = e
                return
            self._bound_event.set()
            # Короткий таймаут: поток гарантированно замечает остановку,
            # даже если close() сокета из другого потока не разбудил recvfrom.
            sock.settimeout(0.25)

            while not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(1024)
                    msg = data.decode('utf-8', errors='ignore')
                    if msg.startswith("PONG_SERVER:"):
                        parts = msg.split(":", 2)
                        if len(parts) >= 2:
                            name = parts[1]
                            session_id = parts[2] if len(parts) > 2 else ""
                            with self._lock:
                                self.servers[addr[0]] = {
                                    "name": name,
                                    "session_id": session_id,
                                    "time": time.time()
                                }
                except socket.timeout:
                    pass
                except OSError as e:
                    if not self._stop_event.is_set():
                        self.last_error = e
                    break
                except Exception:
                    pass

                now = time.time()
                with self._lock:
                    self.servers = {
                        ip: info for ip, info in self.servers.items()
                        if now - info["time"] < 5.0
                    }
        finally:
            self.running = False
            self._stop_event.set()
            self._bound_event.clear()
            self._sock = None
            try:
                sock.close()
            except Exception:
                pass

    def _send_probes(self, sock):
        """Разослать зонды обнаружения по подсетям всех локальных
        интерфейсов (физических и виртуальных VPN-адаптеров).
        Хосты отвечают unicast'ом PONG_SERVER прямо на этот сокет."""
        try:
            targets = _probe_targets(local_ipv4_interfaces())
        except Exception:
            return
        for target in targets:
            try:
                sock.sendto(PROBE_PACKET, (target, BROADCAST_PORT))
            except Exception:
                pass

    def get_servers(self):
        with self._lock:
            return {ip: dict(info) for ip, info in self.servers.items()}


class ServerBroadcaster:
    """Реклама сервера: периодические broadcast-объявления +
    ответы на unicast-зонды обнаружения.

    Unicast-ответы — ключевой путь для виртуальных LAN (Radmin VPN,
    ZeroTier и т.п.): туннель может не пропускать broadcast, но
    адресный UDP до конкретного пира проходит всегда.
    """

    def __init__(self, server_name, session_id=""):
        self.server_name = server_name
        self.session_id = session_id
        self.running = False
        self._thread = None
        self._respond_thread = None
        self.respond_error = None
        self._message = self._make_message()

    def _make_message(self):
        # ':' в имени игрока ломает разбор «имя:сессия» на другой стороне.
        name = (str(self.server_name).replace(':', '-')
                .replace('\r', ' ').replace('\n', ' ').strip()) or "Player"
        session = str(self.session_id).replace(':', '-')
        return f"PONG_SERVER:{name}:{session}".encode('utf-8')

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self.running = True
        self._thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self._thread.start()
        self._respond_thread = threading.Thread(
            target=self._respond_loop, daemon=True)
        self._respond_thread.start()

    def stop(self):
        self.running = False
        for thread in (self._thread, self._respond_thread):
            if (thread is not None and thread.is_alive()
                    and thread is not threading.current_thread()):
                thread.join(timeout=2.0)

    def _broadcast_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        try:
            while self.running:
                for target in directed_broadcast_targets():
                    try:
                        sock.sendto(self._message, (target, BROADCAST_PORT))
                    except Exception:
                        pass
                time.sleep(DISCOVERY_INTERVAL)
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def _respond_loop(self):
        """Слушает зонды PONG_DISCOVER_PROBE и отвечает unicast'ом
        ровно тому, кто спрашивал (работает через VPN-туннели)."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                sock.bind(('', BROADCAST_PORT))
            except OSError as e:
                # Announcements продолжат работать и без ответчика:
                # порт могли занять, например, искатель на том же ПК.
                self.respond_error = e
                return
            sock.settimeout(0.5)
            while self.running:
                try:
                    data, addr = sock.recvfrom(1024)
                except socket.timeout:
                    continue
                except OSError as e:
                    self.respond_error = e
                    break
                if data.startswith(PROBE_PACKET):
                    # Главный путь — unicast именно спрашивавшему
                    # (работает через туннели Radmin/ZeroTier).
                    try:
                        sock.sendto(self._message, addr)
                    except Exception:
                        pass
                    # Дополнительно — немедленное broadcast-объявление:
                    # покрывает случай двух копий на одном ПК, где
                    # unicast двум сокетам на одном порту не доставляется.
                    for target in directed_broadcast_targets():
                        try:
                            sock.sendto(self._message,
                                        (target, BROADCAST_PORT))
                        except Exception:
                            pass
        finally:
            try:
                sock.close()
            except Exception:
                pass


# === Game Server ===
class GameServer:
    """Socket.IO сервер с поддержкой переподключения"""

    def __init__(self, player_name, player_color):
        self.sio = socketio.Server(
            cors_allowed_origins='*',
            async_mode='threading',
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
        )
        self.app = socketio.WSGIApp(self.sio)
        self.player_name = player_name
        self.player_color = player_color

        # Клиент
        self.client_sid = None
        self.client_name = ""
        self.client_color = [255, 70, 70]
        self.client_input = {"up": False, "down": False}

        # Статус соединения
        self.connected = False
        self.last_ping_time = 0

        # Переподключение
        self.disconnected_since = 0  # timestamp
        self.reconnect_deadline = 0  # когда сдаваться
        self.waiting_reconnect = False
        self.gave_up = False  # клиент не вернулся

        # Сессия (для переподключения)
        import uuid
        self.session_id = str(uuid.uuid4())[:8]

        # Callbacks
        self.on_client_connect = None
        self.on_client_disconnect = None
        self.on_client_reconnect = None
        self.on_gave_up = None  # клиент не вернулся за окно
        self.on_client_ready = None

        self.running = False
        self._thread = None
        self._monitor_thread = None
        self._server = None
        self.start_error = None
        self.broadcaster = ServerBroadcaster(player_name, self.session_id)

        self._setup_events()

    def _setup_events(self):
        @self.sio.event
        def connect(sid, environ):
            pass

        @self.sio.event
        def disconnect(sid):
            if sid == self.client_sid:
                self._on_disconnect()

        @self.sio.on('client_ready')
        def on_client_ready(sid, data):
            """Клиент получил настройки и готов играть"""
            if sid == self.client_sid and self.on_client_ready:
                self.on_client_ready()

        @self.sio.on('join')
        def on_join(sid, data):
            if not isinstance(data, dict):
                data = {}
            requested_session = data.get('session_id', '') or ''
            name = data.get('name', '') or ''

            # Тот же игрок (сессия + имя совпали) — переподключение.
            # Принимаем даже если сервер ещё не заметил разрыв старого
            # сокета: раньше клиент в этот момент получал «Server is busy»
            # и навсегда сдавался, хотя сервер принял бы его секундами позже.
            is_same_player = (bool(requested_session) and
                              requested_session == self.session_id and
                              bool(name) and
                              name == self.client_name)
            # Слот свободен только когда никто не подключён и никто не
            # ожидается обратно в окне переподключения.
            slot_free = self.client_sid is None and not self.waiting_reconnect

            if is_same_player:
                # ПЕРЕПОДКЛЮЧЕНИЕ (в т.ч. захват устаревшего sid)
                self.client_sid = sid
                self.client_color = data.get('color', self.client_color)
                self.connected = True
                self.waiting_reconnect = False
                self.gave_up = False
                self.disconnected_since = 0
                self.reconnect_deadline = 0
                self.last_ping_time = time.time()
                self.sio.emit('joined', {
                    'host_name': self.player_name,
                    'host_color': list(self.player_color),
                    'session_id': self.session_id,
                    'reconnected': True,
                }, to=sid)
                if self.on_client_reconnect:
                    self.on_client_reconnect()
            elif slot_free:
                # НОВЫЙ КЛИЕНТ. Важно сбросить gave_up: раньше после
                # ухода предыдущего гостя флаг оставался True, и игра
                # мгновенно показывала «соединение потеряно» уже с новым
                # подключившимся игроком.
                self.client_sid = sid
                self.client_name = name or 'Player 2'
                self.client_color = data.get('color', [255, 70, 70])
                self.connected = True
                self.waiting_reconnect = False
                self.gave_up = False
                self.disconnected_since = 0
                self.reconnect_deadline = 0
                self.last_ping_time = time.time()
                self.sio.emit('joined', {
                    'host_name': self.player_name,
                    'host_color': list(self.player_color),
                    'session_id': self.session_id,
                    'reconnected': False,
                }, to=sid)
                if self.on_client_connect:
                    self.on_client_connect(self.client_name, self.client_color)
            else:
                # УЖЕ ЕСТЬ АКТИВНЫЙ КЛИЕНТ — отклоняем
                self.sio.emit('rejected', {
                    'reason': 'Server is busy'
                }, to=sid)
                try:
                    self.sio.disconnect(sid)
                except Exception:
                    pass

        @self.sio.on('input')
        def on_input(sid, data):
            if sid == self.client_sid and self.connected:
                self.client_input = data if isinstance(data, dict) else {}
                self.last_ping_time = time.time()

        @self.sio.on('client_ping')
        def on_ping(sid, data):
            if sid == self.client_sid:
                self.last_ping_time = time.time()
                try:
                    self.sio.emit('server_pong', {'t': time.time()}, to=sid)
                except Exception:
                    pass

        @self.sio.on('client_disconnect')
        def on_manual_disconnect(sid, data):
            """Клиент решил сам отключиться"""
            if sid == self.client_sid:
                self._on_disconnect()
                # Слот освобождается сразу, а не после окна переподключения
                self.gave_up = True
                self.waiting_reconnect = False
                self.disconnected_since = 0
                self.reconnect_deadline = 0
                if self.on_gave_up:
                    self.on_gave_up()

    def _on_disconnect(self):
        """Обработка разрыва"""
        if not self.connected:
            return
        self.connected = False
        self.client_sid = None
        self.disconnected_since = time.time()
        self.reconnect_deadline = self.disconnected_since + RECONNECT_WINDOW
        self.waiting_reconnect = True
        if self.on_client_disconnect:
            self.on_client_disconnect()

    def start(self, port=GAME_PORT):
        """Запустить сервер. Возвращает True при успехе.

        Раньше make_server создавался в фоновом потоке: если порт был
        занят, поток умирал, но broadcaster продолжал рекламировать
        мёртвый сервер в обнаружении, а лобби — ждать вечно.
        Теперь bind происходит синхронно здесь, реклама — только после
        успешного bind, а ошибка доступна в ``start_error``.
        """
        if (self.running and self._thread is not None
                and self._thread.is_alive()):
            return True

        self.start_error = None
        try:
            from werkzeug.serving import WSGIRequestHandler, make_server

            class _QuietHandler(WSGIRequestHandler):
                """Без access-log'а в консоль на каждый polling-запрос.

                Werkzeug пишет через log(), а не log_message()."""

                def log(self, type, message, *args):
                    pass

                def log_message(self, format, *args):
                    pass

            try:
                self._server = make_server(
                    '0.0.0.0', port, self.app, threaded=True,
                    request_handler=_QuietHandler,
                )
            except SystemExit:
                # werkzeug.serving.make_server САМ вызывает sys.exit(1)
                # при EADDRINUSE ("Port ... is in use"). В фоновом потоке
                # это лишь убивало поток (старое поведение), а в главном
                # убьёт всю игру — перехватываем и превращаем в ошибку bind.
                raise OSError(
                    f"Address already in use: port {port}")
        except OSError as e:
            self.start_error = e
            self.running = False
            self._server = None
            print(f"[botyarapong] Failed to start game server "
                  f"on port {port}: {e}", file=sys.stderr)
            return False

        self.running = True

        def run_server():
            try:
                self._server.serve_forever()
            except Exception as e:
                print(f"[botyarapong] Game server error: {e}",
                      file=sys.stderr)

        self._thread = threading.Thread(target=run_server, daemon=True)
        self._thread.start()

        # Мониторинг соединения
        if (self._monitor_thread is None
                or not self._monitor_thread.is_alive()):
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, daemon=True
            )
            self._monitor_thread.start()

        # Рекламируем сервер только теперь, когда он реально слушает порт
        self.broadcaster.start()
        return True

    def _monitor_loop(self):
        """Проверка живости соединения"""
        while self.running:
            time.sleep(1.0)
            now = time.time()

            # Проверка таймаута пинга
            if self.connected and self.last_ping_time > 0:
                if now - self.last_ping_time > PING_TIMEOUT:
                    self._on_disconnect()

            # Проверка окна переподключения
            if self.waiting_reconnect and now > self.reconnect_deadline:
                self.waiting_reconnect = False
                self.gave_up = True
                if self.on_gave_up:
                    self.on_gave_up()

    def send_state(self, state):
        """Отправить игровое состояние клиенту"""
        if self.client_sid and self.connected:
            try:
                self.sio.emit('game_state', state, to=self.client_sid)
            except Exception:
                pass

    def send_start_config(self, config):
        """Отправить клиенту параметры матча и сигнал старта"""
        if self.client_sid and self.connected:
            try:
                self.sio.emit('game_start', config, to=self.client_sid)
            except Exception:
                pass

    def get_reconnect_status(self):
        """Возвращает (waiting: bool, time_left: float, gave_up: bool)"""
        if self.gave_up:
            return (False, 0, True)
        if self.waiting_reconnect:
            time_left = max(0, self.reconnect_deadline - time.time())
            return (True, time_left, False)
        return (False, 0, False)

    def force_disconnect(self):
        """Форсированное отключение (по кнопке)"""
        self.waiting_reconnect = False
        self.gave_up = True
        self.connected = False
        self.client_sid = None
        self.disconnected_since = 0
        self.reconnect_deadline = 0

    def stop(self):
        self.running = False
        self.broadcaster.stop()
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass

    def get_client_input(self):
        if not self.connected:
            return {"up": False, "down": False}
        return dict(self.client_input)


# === Game Client ===
class GameClient:
    """Socket.IO клиент с переподключением"""

    def __init__(self, player_name, player_color):
        self.sio = socketio.Client(
            reconnection=False,  # Свой механизм
            request_timeout=5,
        )
        self.player_name = player_name
        self.player_color = player_color

        self.connected = False
        self.host_name = ""
        self.host_color = [0, 150, 255]
        self.game_state = None
        self.session_id = ""
        self.server_ip = ""
        self.server_port = GAME_PORT

        # Переподключение
        self.disconnected_since = 0
        self.reconnect_deadline = 0
        self.waiting_reconnect = False
        self.gave_up = False
        self.last_pong_time = 0
        self._reconnect_thread = None
        self._ping_thread = None
        self._reconnecting = False

        # Callbacks
        self.on_connect_callback = None
        self.on_state_callback = None
        self.on_disconnect_callback = None
        self.on_reconnect_callback = None
        self.on_gave_up_callback = None
        self.on_rejected_callback = None
        self.on_client_ready = None
        self.start_config = None
        self.on_start_callback = None

        self._setup_events()

    def send_ready(self):
        if self.connected:
            try:
                self.sio.emit('client_ready', {})
            except Exception:
                pass

    def _setup_events(self):
        @self.sio.event
        def connect():
            self.sio.emit('join', {
                'name': self.player_name,
                'color': list(self.player_color),
                'session_id': self.session_id,
            })

        @self.sio.event
        def disconnect():
            self._on_disconnect()

        @self.sio.on('game_start')
        def on_game_start(data):
            self.start_config = data
            self.waiting_reconnect = False
            if self.on_start_callback:
                self.on_start_callback(data)

        @self.sio.on('joined')
        def on_joined(data):
            self.host_name = data.get('host_name', 'Host')
            self.host_color = data.get('host_color', [0, 150, 255])
            self.session_id = data.get('session_id', '')
            self.connected = True
            self.waiting_reconnect = False
            self.gave_up = False
            self.disconnected_since = 0
            self.last_pong_time = time.time()

            if data.get('reconnected'):
                if self.on_reconnect_callback:
                    self.on_reconnect_callback()
            else:
                if self.on_connect_callback:
                    self.on_connect_callback()

        @self.sio.on('game_state')
        def on_state(data):
            self.game_state = data
            self.last_pong_time = time.time()
            if self.on_state_callback:
                self.on_state_callback(data)

        @self.sio.on('server_pong')
        def on_pong(data):
            self.last_pong_time = time.time()

        @self.sio.on('rejected')
        def on_rejected(data):
            # Во время переподключения отказ временного характера:
            # сервер мог ещё не заметить разрыв. Не сдаёмся окончательно,
            # цикл переподключения продолжит попытки до дедлайна.
            if self.waiting_reconnect or self._reconnecting:
                return
            reason = data.get('reason', 'Rejected') \
                if isinstance(data, dict) else 'Rejected'
            self.gave_up = True
            self.connected = False
            if self.on_rejected_callback:
                self.on_rejected_callback(reason)

    def _on_disconnect(self):
        """Обработка разрыва"""
        if not self.connected and not self._reconnecting:
            return
        was_connected = self.connected
        self.connected = False
        if was_connected:
            self.disconnected_since = time.time()
            self.reconnect_deadline = self.disconnected_since + RECONNECT_WINDOW
            self.waiting_reconnect = True

            if self.on_disconnect_callback:
                self.on_disconnect_callback()

            # Стартуем переподключение
            self._start_reconnect_loop()

    def _start_reconnect_loop(self):
        """Автоматические попытки переподключения"""
        if self._reconnect_thread and self._reconnect_thread.is_alive():
            return

        def reconnect_loop():
            self._reconnecting = True
            while (self.waiting_reconnect and
                   time.time() < self.reconnect_deadline and
                   not self.gave_up):
                try:
                    if self.sio.connected:
                        try:
                            self._disconnect_sio()
                        except Exception:
                            pass
                        time.sleep(0.3)

                    self.sio.connect(
                        f'http://{self.server_ip}:{self.server_port}',
                        wait_timeout=3,
                    )
                    # Успех — коннект → connect() эвент сработает, ждём
                    # 'joined' короткими poll'ами (не рвём медленный join)
                    for _ in range(20):
                        if self.connected:
                            break
                        time.sleep(0.1)
                    if self.connected:
                        break
                except Exception:
                    pass
                time.sleep(RECONNECT_ATTEMPT_INTERVAL)

            self._reconnecting = False

            # Если не переподключились
            if not self.connected and self.waiting_reconnect:
                self.waiting_reconnect = False
                self.gave_up = True
                if self.on_gave_up_callback:
                    self.on_gave_up_callback()

        self._reconnect_thread = threading.Thread(
            target=reconnect_loop, daemon=True
        )
        self._reconnect_thread.start()

    def _start_ping_loop(self):
        """Периодическая отправка пинга"""
        if self._ping_thread and self._ping_thread.is_alive():
            return

        def ping_loop():
            while not self.gave_up:
                if self.connected:
                    try:
                        self.sio.emit('client_ping', {'t': time.time()})
                    except Exception:
                        pass

                    # Проверка pong-таймаута
                    if (self.last_pong_time > 0 and
                            time.time() - self.last_pong_time > PING_TIMEOUT):
                        # Похоже, сервер умер
                        try:
                            self._disconnect_sio()
                        except Exception:
                            pass
                        self._on_disconnect()

                time.sleep(PING_INTERVAL)

        self._ping_thread = threading.Thread(target=ping_loop, daemon=True)
        self._ping_thread.start()

    def connect_to(self, ip, port=GAME_PORT):
        """Первое подключение к серверу"""
        self.server_ip = ip
        self.server_port = port
        try:
            self.sio.connect(f'http://{ip}:{port}', wait_timeout=5)
            # Ждём подтверждения от сервера
            for _ in range(50):
                if self.connected:
                    break
                time.sleep(0.1)

            if self.connected:
                self._start_ping_loop()
                return True
            # Неудача: не оставляем полуоткрытый сокет и не занимаем
            # слот на сервере «призраком» без пинг-цикла.
            try:
                self._disconnect_sio()
            except Exception:
                pass
            return False
        except Exception as e:
            print(f"Connection failed: {e}", file=sys.stderr)
            try:
                self._disconnect_sio()
            except Exception:
                pass
            return False

    def send_input(self, input_data):
        if self.connected:
            try:
                self.sio.emit('input', input_data)
            except Exception:
                pass

    def get_reconnect_status(self):
        """Возвращает (waiting: bool, time_left: float, gave_up: bool)"""
        if self.gave_up:
            return (False, 0, True)
        if self.waiting_reconnect:
            time_left = max(0, self.reconnect_deadline - time.time())
            return (True, time_left, False)
        return (False, 0, False)

    def force_disconnect(self):
        """Форсированное отключение (по кнопке пользователя)"""
        self.waiting_reconnect = False
        self.gave_up = True
        self.connected = False
        try:
            self.sio.emit('client_disconnect', {})
        except Exception:
            pass
        try:
            self._disconnect_sio()
        except Exception:
            pass

    def _disconnect_sio(self, timeout=3.0):
        """Отключение сокета с ограниченной ожиданием.

        engineio Client.disconnect() без таймаута ждёт завершения
        потока чтения (read_loop_task.join()): при гонке connect/
        disconnect поток чтения может не завершиться никогда, и
        вызывающий поток (UI, тест) виснет навсегда. Событие
        'disconnect' при этом срабатывает ДО join'а, поэтому просто
        не ждём дольше timeout и не даём зависшему отключению
        блокировать игру.
        """
        def _run():
            try:
                self.sio.disconnect()
            except Exception:
                pass

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        thread.join(timeout=timeout)

    def disconnect(self):
        self.gave_up = True
        self.waiting_reconnect = False
        self.connected = False
        try:
            self._disconnect_sio()
        except Exception:
            pass

    def get_state(self):
        return self.game_state
