"""Регрессионные тесты: сеть (обнаружение/переподключение) и геймплей.

Каждый тест соответствует реально найденному багу — см. описания.
"""
import json
import os
import socket
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

import network as network_module
from network import (
    GameClient, GameServer, ServerBroadcaster, ServerDiscovery,
    directed_broadcast_targets,
)
from objects import Ball, Paddle, check_paddle_ball_collision
from powerups import PowerUp, PowerUpManager
from effects import ParticleSystem
from settings import DEFAULT_SETTINGS, Settings, STATE_GAME, STATE_GAME_OVER

FIELD = (0, 0, 800, 450)


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.init()
    pygame.font.init()
    yield
    pygame.font.quit()
    pygame.quit()


def free_tcp_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_for(predicate, timeout=10.0, desc="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {desc}")


@pytest.fixture
def server():
    srv = GameServer("HostPlayer", [0, 150, 255])
    port = free_tcp_port()
    assert srv.start(port=port) is True
    srv._test_port = port
    yield srv
    srv.stop()


@pytest.fixture
def client(server):
    cli = GameClient("Guest", [255, 70, 70])
    assert cli.connect_to("127.0.0.1", server._test_port) is True
    yield cli
    cli.disconnect()


# =====================================================================
# Discovery
# =====================================================================

class TestDiscovery:
    def test_listener_records_unicast_broadcast(self, monkeypatch):
        port = free_tcp_port()
        monkeypatch.setattr(network_module, "BROADCAST_PORT", port)
        disc = ServerDiscovery()
        disc.start_listening()
        try:
            # Поток слушателя биндится асинхронно — шлём с повторами,
            # как это делает настоящий broadcaster раз в секунду.
            def _sent_and_found():
                sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sender.sendto(b"PONG_SERVER:Tester:abcd1234",
                                  ("127.0.0.1", port))
                finally:
                    sender.close()
                time.sleep(0.2)
                return "127.0.0.1" in disc.get_servers()

            wait_for(_sent_and_found, timeout=6,
                     desc="discovery via unicast")
            found = disc.get_servers()["127.0.0.1"]
            assert found["name"] == "Tester"
            assert found["session_id"] == "abcd1234"
            assert disc.last_error is None
            assert disc.running
        finally:
            disc.stop()
        assert not disc._thread.is_alive()

    def test_broadcaster_is_seen_by_listener(self, monkeypatch):
        port = free_tcp_port()
        monkeypatch.setattr(network_module, "BROADCAST_PORT", port)
        disc = ServerDiscovery()
        disc.start_listening()
        broadcaster = ServerBroadcaster("RoomOne", "sess42")
        broadcaster.start()
        try:
            try:
                wait_for(lambda: bool(disc.get_servers()),
                         timeout=6, desc="broadcast discovery")
            except AssertionError:
                pytest.skip("UDP broadcast unavailable in this environment")
            names = [info["name"] for info in disc.get_servers().values()]
            assert "RoomOne" in names
        finally:
            broadcaster.stop()
            disc.stop()

    def test_bind_failure_is_reported_not_silent(self, monkeypatch):
        port = free_tcp_port()
        monkeypatch.setattr(network_module, "BROADCAST_PORT", port)
        occupier = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        occupier.bind(("", port))
        disc = ServerDiscovery()
        disc.start_listening()
        try:
            wait_for(lambda: disc.last_error is not None,
                     timeout=5, desc="discovery bind error")
            assert not disc.running
            # last_error выставляется раньше завершения потока:
            # ждём фактического выхода, а не проверяем is_alive()
            # в случайный момент.
            wait_for(lambda: not disc._thread.is_alive(),
                     timeout=2, desc="listener thread exit")
        finally:
            disc.stop()
            occupier.close()

    def test_broadcast_targets_include_directed(self):
        targets = directed_broadcast_targets()
        assert "<broadcast>" in targets
        for target in targets:
            assert ":" not in target


# =====================================================================
# Server / client transport
# =====================================================================

class TestNetworkTransport:
    def test_join_input_and_state_roundtrip(self, server, client):
        assert client.connected
        assert client.host_name == "HostPlayer"
        assert server.client_name == "Guest"
        assert server.session_id == client.session_id

        client.send_input({"up": True, "down": False})
        wait_for(lambda: server.get_client_input().get("up") is True,
                 timeout=5, desc="server receives input")

        server.send_state({"score": [3, 1]})
        wait_for(lambda: client.get_state() == {"score": [3, 1]},
                 timeout=5, desc="client receives state")

    def test_second_client_rejected_while_first_connected(
            self, server, client):
        port = server._test_port
        intruder = GameClient("Intruder", [1, 2, 3])
        assert intruder.connect_to("127.0.0.1", port) is False
        intruder.disconnect()
        # Первый игрок не вытеснен
        assert server.client_name == "Guest"
        assert server.connected
        assert client.connected

    def test_port_in_use_fails_loudly_without_advertising(self):
        blocker = socket.socket()
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        blocker.bind(("0.0.0.0", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        srv = GameServer("Host", [0, 150, 255])
        try:
            # Раньше: поток умирал, а broadcaster всё равно рекламировал
            # сервер. Теперь start() честно возвращает False.
            assert srv.start(port=port) is False
            assert srv.start_error is not None
            assert not srv.broadcaster.running
            assert not srv.running
        finally:
            srv.stop()
            blocker.close()

    def test_double_stop_is_safe(self, server, client):
        server.stop()
        server.stop()  # не должен висеть/падать


class TestReconnect:
    def test_same_session_reconnects_after_abrupt_drop(self, server, client):
        reconnected = []
        server.on_client_reconnect = lambda: reconnected.append(True)
        client.on_reconnect_callback = lambda: reconnected.append(True)

        # Обрыв без вежливого client_disconnect. Ожидание ограничено:
        # голый sio.disconnect() внутри join'ит поток чтения engineio
        # без таймаута и на медленном раннере вешал тест навсегда.
        client._disconnect_sio()

        wait_for(lambda: client.connected and reconnected,
                 timeout=15, desc="auto reconnect same session")
        assert server.connected
        assert server.waiting_reconnect is False

    def test_rejoin_accepted_before_server_notices_drop(self, server, client):
        """Гонка: клиент переподключился, а сервер ещё считает старый
        сокет живым. Раньше — 'Server is busy' + вечный gave_up."""
        session = server.session_id
        server.client_sid = "STALE-DEAD-SID"
        server.connected = True
        server.waiting_reconnect = False

        again = GameClient("Guest", [255, 70, 70])
        again.session_id = session
        assert again.connect_to("127.0.0.1", server._test_port) is True
        assert again.connected
        assert again.gave_up is False
        assert server.connected
        assert server.client_sid != "STALE-DEAD-SID"
        again.disconnect()

    def test_new_client_after_gave_up_is_not_poisoned(self, server):
        """После ухода гостя gave_up оставался True: уже подключившийся
        новый игрок мгновенно получал экран 'connection lost'."""
        server.force_disconnect()
        assert server.get_reconnect_status() == (False, 0, True)

        newcomer = GameClient("NewGuy", [9, 9, 9])
        assert newcomer.connect_to("127.0.0.1",
                                   server._test_port) is True
        assert server.get_reconnect_status() == (False, 0, False)
        assert server.gave_up is False
        newcomer.disconnect()


# =====================================================================
# Gameplay regressions
# =====================================================================

def make_ball(**overrides):
    ball = Ball(FIELD)
    ball.reset(1)
    ball.rel_x = 0.5
    ball.rel_y = 0.5
    ball.vel_x = 0.5
    ball.vel_y = 0.0
    ball.last_hit_by = 1
    for key, value in overrides.items():
        setattr(ball, key, value)
    return ball


def make_paddles():
    return [Paddle(1, (0, 150, 255), FIELD),
            Paddle(2, (255, 70, 70), FIELD)]


class TestPowerups:
    def test_powerup_activates_exactly_once(self):
        # fireball: скорость ×1.5 один раз, а не ×1.5²
        mgr = PowerUpManager(FIELD)
        ball = make_ball()
        mgr.powerups.append(PowerUp("fireball", 0.5, 0.5, FIELD))
        mgr.round_timer = 99
        mgr.update(0.016, [ball], make_paddles(), ParticleSystem())
        assert ball.get_speed() == pytest.approx(0.75, abs=0.01)

        # snail: ×0.3 один раз, а не ×0.09
        mgr = PowerUpManager(FIELD)
        ball = make_ball()
        mgr.powerups.append(PowerUp("snail", 0.5, 0.5, FIELD))
        mgr.round_timer = 99
        mgr.update(0.016, [ball], make_paddles(), ParticleSystem())
        assert ball.get_speed() == pytest.approx(0.15, abs=0.01)

        # multifruit: 3 мяча, а не 5
        mgr = PowerUpManager(FIELD)
        ball = make_ball()
        balls = [ball]
        mgr.powerups.append(PowerUp("multifruit", 0.5, 0.5, FIELD))
        mgr.round_timer = 99
        mgr.update(0.016, balls, make_paddles(), ParticleSystem())
        assert len(balls) == 3

    def test_portals_do_not_trap_ball(self):
        mgr = PowerUpManager(FIELD)
        ball = make_ball(vel_x=0.0, vel_y=0.0)
        ball.rel_x, ball.rel_y = 0.3, 0.5
        mgr.portals = {
            "blue": {"x": 0.3, "y": 0.5},
            "orange": {"x": 0.7, "y": 0.5},
            "timer": 10,
        }
        paddles = make_paddles()
        for _ in range(10):
            mgr._update_field_effects(0.016, [ball], paddles)
            assert ball.rel_x == pytest.approx(0.7)
            assert ball.rel_y == pytest.approx(0.5)

    def test_bomb_arms_the_ball(self):
        mgr = PowerUpManager(FIELD)
        ball = make_ball()
        mgr._activate(PowerUp("bomb", 0.5, 0.5, FIELD), 1,
                      make_paddles(), [ball], ParticleSystem())
        # game.py при ударе о ракетку смотрит именно этот флаг
        assert ball._is_bomb is True

    def test_ghost_passes_through_paddle(self):
        paddles = make_paddles()
        paddles[1].rel_y = 0.5
        ball = make_ball()
        ball.ghost = True
        ball.ghost_uses = 1
        ball.last_hit_by = 1
        ball.rel_x = 0.955
        ball.rel_y = 0.5
        ball.vel_x = 0.5
        ball.vel_y = 0.0

        for _ in range(10):
            hit = check_paddle_ball_collision(paddles[1], ball, None)
            assert hit is False
            assert ball.vel_x == pytest.approx(0.5)  # не отскочил назад
            ball.rel_x += ball.vel_x * 0.016

        assert ball.rel_x > 0.98          # пролетел сквозь ракетку
        assert ball.ghost_uses == 0       # заряд потрачен ровно один раз
        assert ball.ghost is False

    def test_serialized_powerups_reach_the_client(self):
        """Гость в сетевом powerup-матче раньше не видел ничего:
        ни улучшения, ни порталы/блоки/чёрную дыру."""
        host_mgr = PowerUpManager(FIELD)
        host_mgr.powerups.append(PowerUp("fireball", 0.4, 0.4, FIELD))
        host_mgr._spawn_blocks()
        host_mgr._spawn_speed_plates(10)
        host_mgr.portals = {
            "blue": {"x": 0.3, "y": 0.5},
            "orange": {"x": 0.7, "y": 0.5},
            "timer": 9,
        }
        host_mgr.black_hole = {"x": 0.5, "y": 0.5, "timer": 5}
        data = host_mgr.serialize()

        guest_mgr = PowerUpManager(FIELD)
        guest_mgr.apply_serialized(data)

        assert [p.type for p in guest_mgr.powerups] == ["fireball"]
        assert guest_mgr.powerups[0].rel_x == pytest.approx(0.4)
        assert len(guest_mgr.blocks) == 8
        assert all("rect" in b for b in guest_mgr.blocks)
        assert len(guest_mgr.speed_plates) == 3
        assert guest_mgr.portals["orange"]["x"] == 0.7
        assert guest_mgr.black_hole["timer"] == 5


class TestGameNetworkSync:
    def test_host_game_over_reaches_client(self, monkeypatch):
        from game import Game

        class _NoKeys:
            def __getitem__(self, key):
                return False

        monkeypatch.setattr(
            pygame.key, "get_pressed", lambda: _NoKeys())

        port = free_tcp_port()
        srv = GameServer("Host", [0, 150, 255])
        assert srv.start(port=port) is True
        cli = GameClient("Guest", [255, 70, 70])
        screen = pygame.Surface((1280, 720))
        try:
            assert cli.connect_to("127.0.0.1", port) is True
            host = Game(screen, mode="network", game_mode="normal",
                        p1_color=(0, 150, 255), p2_color=(255, 70, 70),
                        max_score=1, network_server=srv)
            guest = Game(screen, mode="network", game_mode="normal",
                         p1_color=(0, 150, 255),
                         p2_color=(255, 70, 70),
                         max_score=1, network_client=cli)
            host.state = STATE_GAME
            guest.state = STATE_GAME

            ball = host.balls[0]
            ball.rel_x, ball.rel_y = 1.06, 0.1
            ball.vel_x, ball.vel_y = 0.5, 0.0
            ball.is_fake = False
            host.paddles[1].rel_y = 0.9

            for _ in range(60):
                host.update(1 / 60)
                if host.state == STATE_GAME_OVER:
                    break
            assert host.state == STATE_GAME_OVER
            assert host.winner == 1

            wait_for(
                lambda: (cli.get_state() or {}).get("game_state")
                == "game_over",
                timeout=8, desc="guest receives game_over state")

            for _ in range(10):
                guest.update(1 / 60)
            assert guest.state == STATE_GAME_OVER
            assert guest.winner == 1
        finally:
            cli.disconnect()
            srv.stop()


class TestAiPrediction:
    def test_prediction_bounces_respected(self):
        from ai import Bot
        paddles = make_paddles()
        paddle = paddles[1]  # правый, летит к нему

        def predict(difficulty):
            bot = Bot(difficulty)
            bot.perceived_ball_x = 0.5
            bot.perceived_ball_y = 0.2
            bot.perceived_ball_vx = 0.5
            bot.perceived_ball_vy = 1.0
            return bot._predict_y(paddle)

        # t=0.91, сырой y=1.11: hard (3 отскока) -> 0.89,
        # easy (0 отскоков) -> clamp 0.95.
        assert predict("hard") == pytest.approx(0.89, abs=0.02)
        assert predict("easy") == pytest.approx(0.95, abs=0.01)


class TestSettingsSanitize:
    def test_wrong_types_in_config_do_not_crash(self, tmp_path):
        cfg = tmp_path / "settings.json"
        cfg.write_text(json.dumps({
            "resolution": "bad",
            "p1_color": [999, -5],
            "last_max_score": "x",
            "player_name": 123,
            "fullscreen": "yes",
            "language": "xx",
            "last_game_mode": "bogus",
            "last_bot_difficulty": "impossible",
        }), encoding="utf-8")

        s = Settings(settings_file=str(cfg))
        assert s.resolution == tuple(DEFAULT_SETTINGS["resolution"])
        assert s.p1_color == tuple(DEFAULT_SETTINGS["p1_color"])
        assert s.last_max_score == DEFAULT_SETTINGS["last_max_score"]
        assert s.player_name == DEFAULT_SETTINGS["player_name"]
        assert s.fullscreen is True
        assert s.get("language") == "en"
        assert s.last_game_mode == "normal"
        assert s.last_bot_difficulty == "medium"
        # clamp больше не падает на типах
        assert max(1, min(21, s.last_max_score)) == 7


class TestMenuWiring:
    def test_lobby_reconnect_callback_is_wired(self):
        """В меню не назначался on_client_reconnect: после обрыва
        в лобби кнопка Start не возвращалась, хотя гость вернулся."""
        from menu import Menu
        screen = pygame.Surface((1280, 720))
        menu = Menu(screen)
        try:
            menu._create_server()
            if menu.server is None:
                pytest.skip("default game port is busy on this machine")
            assert callable(menu.server.on_client_reconnect)
            menu._on_client_reconnect()
            assert menu.lobby_ready is True
            assert menu.status_key == "network.joined"
        finally:
            menu.cleanup()
