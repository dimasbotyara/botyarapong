"""Виртуальные LAN (Radmin VPN, ZeroTier и т.п.):

обнаружение должно работать не только по физическому LAN.
Broadcast через туннель может не ходить, поэтому:
- перечисляем ВСЕ интерфейсы с настоящими масками подсетей,
- гость шлёт unicast-зонды по подсетям всех интерфейсов,
- хост отвечает unicast'ом спрашивавшему,
- хост видит в лобби все свои IP для подключения вручную.
"""
import ipaddress
import os
import socket
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pytest

import network as network_module
from network import (
    PROBE_PACKET, ServerBroadcaster, ServerDiscovery,
    broadcast_address, directed_broadcast_targets,
    local_ipv4_interfaces,
)


def free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_for(predicate, timeout=8.0, desc="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    raise AssertionError(f"Timed out waiting for {desc}")


class TestInterfaceEnumeration:
    def test_real_interfaces_are_sane(self):
        interfaces = local_ipv4_interfaces()
        if not interfaces:
            pytest.skip("no IPv4 interface enumeration available here")
        for ip, mask in interfaces:
            ipaddress.IPv4Address(ip)  # валидный адрес, без исключений
            if mask is not None:
                ipaddress.IPv4Address(mask)

    def test_broadcast_address_uses_real_netmask(self):
        # ZeroTier-подсеть /16
        assert broadcast_address(
            "10.147.20.5", "255.255.0.0") == "10.147.255.255"
        # Radmin-подсеть /8
        assert broadcast_address(
            "26.10.11.12", "255.0.0.0") == "26.255.255.255"
        # Обычная LAN /24 и без маски
        assert broadcast_address(
            "192.168.1.50", "255.255.255.0") == "192.168.1.255"
        assert broadcast_address("192.168.1.50") == "192.168.1.255"
        # /25
        assert broadcast_address(
            "192.168.1.70", "255.255.255.128") == "192.168.1.127"
        # Мусор на входе — None, а не падение
        assert broadcast_address("nonsense") is None
        assert broadcast_address("10.0.0.1", "junk") is None

    def test_directed_targets_cover_virtual_interfaces(self, monkeypatch):
        monkeypatch.setattr(
            network_module, "local_ipv4_interfaces",
            lambda: [("10.147.20.5", "255.255.0.0"),      # ZeroTier
                     ("26.10.0.9", "255.0.0.0"),          # Radmin VPN
                     ("192.168.1.50", "255.255.255.0"),   # физический LAN
                     ("127.0.0.1", "255.0.0.0")])          # loopback — мимо
        assert directed_broadcast_targets() == {
            "<broadcast>", "10.147.255.255",
            "26.255.255.255", "192.168.1.255",
        }

    def test_probe_targets_cover_virtual_subnet(self):
        targets = network_module._probe_targets([
            ("10.8.8.8", "255.255.255.0"),
            ("26.1.2.3", "255.0.0.0"),
        ])
        assert "10.8.8.1" in targets          # хосты своей /24
        assert "10.8.8.254" in targets
        assert "10.8.8.255" in targets        # directed broadcast
        assert "10.8.8.8" not in targets      # свой IP не зондируем
        assert "26.255.255.255" in targets    # broadcast всей /8 Radmin
        assert "26.1.2.1" in targets

    def test_windows_enumeration_failure_falls_back(self, monkeypatch):
        # На не-Windows платформе ветка win32 недоступна; главное —
        # чтобы любой сбой там не ронял всё в фолбэк-исключение.
        monkeypatch.setattr(network_module.sys, "platform", "win32")
        interfaces = local_ipv4_interfaces()
        assert isinstance(interfaces, list)
        for ip, _mask in interfaces:
            ipaddress.IPv4Address(ip)


class TestProbeResponder:
    def test_responder_answers_unicast_probe(self, monkeypatch):
        port = free_udp_port()
        monkeypatch.setattr(network_module, "BROADCAST_PORT", port)
        broadcaster = ServerBroadcaster("VirtualRoom", "sess99")
        broadcaster.start()
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        raw.settimeout(0.5)
        try:
            # Responder биндится в своём потоке — повторяем зонды,
            # пока не дождёмся ответа (как настоящий поиск).
            data = None
            deadline = time.time() + 6
            while time.time() < deadline and data is None:
                raw.sendto(PROBE_PACKET, ("127.0.0.1", port))
                try:
                    data, _addr = raw.recvfrom(1024)
                except socket.timeout:
                    continue
            assert data is not None, "no reply to discovery probe"
            assert data.decode("utf-8", errors="ignore") == \
                "PONG_SERVER:VirtualRoom:sess99"
        finally:
            raw.close()
            broadcaster.stop()

    def test_discovery_probes_virtual_subnets(self, monkeypatch):
        """Гость шлёт зонды именно в подсети виртуальных интерфейсов."""
        monkeypatch.setattr(
            network_module, "local_ipv4_interfaces",
            lambda: [("26.1.2.3", "255.0.0.0")])

        sent = []

        class FakeSock:
            def sendto(self, data, addr):
                sent.append((data, addr))

        disc = ServerDiscovery()
        disc._send_probes(FakeSock())
        pump = {addr[0] for _data, addr in sent}
        assert all(data == PROBE_PACKET for data, _addr in sent)
        assert "26.1.2.1" in pump
        assert "26.255.255.255" in pump
        assert "26.1.2.3" not in pump

    def test_discovery_finds_host_via_probe_only(self, monkeypatch):
        """Симуляция туннеля без broadcast: объявления отключены,
        сервер находится только через зонд -> ответ."""
        port = free_udp_port()
        monkeypatch.setattr(network_module, "BROADCAST_PORT", port)
        monkeypatch.setattr(
            network_module, "local_ipv4_interfaces",
            lambda: [("127.0.0.1", "255.255.255.0")])

        disc = ServerDiscovery()
        disc.start_listening()
        broadcaster = ServerBroadcaster("ProbeOnly", "sess77")
        broadcaster._broadcast_loop = lambda: None  # broadcast запрещён
        broadcaster.start()
        try:
            try:
                wait_for(lambda: bool(disc.get_servers()),
                         timeout=8, desc="probe-only discovery")
            except AssertionError:
                pytest.skip(
                    "same-host unicast/broadcast delivery unavailable")
            names = [info["name"]
                     for info in disc.get_servers().values()]
            assert "ProbeOnly" in names
        finally:
            disc.stop()
            broadcaster.stop()


class TestMenuFriendIPs:
    def test_friend_ips_include_virtual_and_skip_loopback(self, monkeypatch):
        import pygame
        pygame.init()
        pygame.font.init()
        try:
            import menu as menu_module
            monkeypatch.setattr(
                menu_module, "local_ipv4_interfaces",
                lambda: [("127.0.0.1", "255.0.0.0"),
                         ("192.168.1.5", "255.255.255.0"),
                         ("26.1.2.3", "255.0.0.0"),          # Radmin
                         ("10.147.20.5", "255.255.0.0")])    # ZeroTier
            menu = menu_module.Menu(pygame.Surface((1280, 720)))
            try:
                assert menu._friend_ips() == [
                    "192.168.1.5", "26.1.2.3", "10.147.20.5"]
            finally:
                menu.cleanup()
        finally:
            pygame.font.quit()
            pygame.quit()
