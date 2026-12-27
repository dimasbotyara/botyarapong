# main.py — Точка входа
import os
import sys

if any(flag in sys.argv[1:] for flag in ("--version", "--config-dir")):
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402
from settings import (  # noqa: E402
    APP_NAME, APP_VERSION, BASE_DIR, CONFIG_DIR,
    settings, MODE_BOT, MODE_NETWORK,
)
from menu import Menu  # noqa: E402
from game import Game  # noqa: E402


def _safe_print(message, stream=None):
    target = stream if stream is not None else sys.stdout
    if target is not None:
        print(message, file=target)


def run_self_check():
    """Проверка ресурсов, шрифтов, путей конфигов и сетевых модулей."""
    from fonts import FONT_PATHS
    import simple_websocket  # noqa: F401
    import socketio
    import websocket  # noqa: F401
    from werkzeug.serving import make_server  # noqa: F401

    pygame.font.init()
    try:
        missing = [
            f"{key}: {path}"
            for key, path in FONT_PATHS.items()
            if not os.path.isfile(path)
        ]
        if missing:
            _safe_print(
                "Missing font resources:\n  " + "\n  ".join(missing),
                sys.stderr,
            )
            return 1

        for key, path in FONT_PATHS.items():
            pygame.font.Font(path, 16)
        pygame.font.Font(None, 24)
    finally:
        pygame.font.quit()

    socketio.Server(async_mode="threading")
    socketio.Client(reconnection=False)

    if os.path.abspath(CONFIG_DIR) == os.path.abspath(
        os.path.join(BASE_DIR, "saves")
    ):
        _safe_print(
            f"CONFIG_DIR points into application directory: {CONFIG_DIR}",
            sys.stderr,
        )
        return 1

    _safe_print(f"{APP_NAME} v{APP_VERSION}: self-check OK")
    _safe_print(f"resources: {BASE_DIR}")
    _safe_print(f"config:    {CONFIG_DIR}")
    return 0


def create_screen():
    res = settings.resolution
    flags = pygame.RESIZABLE

    if settings.fullscreen:
        flags |= pygame.FULLSCREEN
        info = pygame.display.Info()
        res = (info.current_w, info.current_h)

    screen = pygame.display.set_mode(res, flags)
    pygame.display.set_caption("botyarapong")
    return screen


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if "--version" in args:
        _safe_print(f"{APP_NAME} v{APP_VERSION}")
        return 0
    if "--config-dir" in args:
        _safe_print(CONFIG_DIR)
        return 0
    if "--check" in args:
        return run_self_check()

    pygame.init()
    screen = create_screen()
    clock = pygame.time.Clock()

    menu = Menu(screen)
    game = None
    running = True

    while running:
        dt = clock.tick(60) / 1000.0
        dt = min(dt, 0.05)

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
                break

            if event.type == pygame.VIDEORESIZE:
                if not settings.fullscreen:
                    settings.resolution = (event.w, event.h)
                    screen = pygame.display.set_mode(
                        (event.w, event.h), pygame.RESIZABLE
                    )
                    if game:
                        game.screen = screen
                        game.resize(event.w, event.h)
                    else:
                        menu.screen = screen
                        menu.resize(event.w, event.h)

            if game:
                result = game.handle_event(event)
                if result == "menu":
                    if game.network_server:
                        game.network_server.stop()
                    if game.network_client:
                        game.network_client.disconnect()
                    game = None
                    menu = Menu(screen)
            else:
                result = menu.handle_event(event)

                if result == "exit":
                    running = False
                    break

                elif result == "apply_settings":
                    screen = create_screen()
                    menu = Menu(screen)

                elif isinstance(result, dict):
                    action = result.get("action")
                    if action == "start_game":
                        mode = result["mode"]
                        game_mode = result.get(
                            "game_mode", settings.last_game_mode
                        )
                        max_score = result.get(
                            "max_score", settings.last_max_score
                        )

                        p1_color = settings.p1_color
                        p2_color = settings.p2_color
                        p1_name = settings.player_name
                        p2_name = "Player 2"
                        server = None
                        client = None
                        difficulty = result.get(
                            "difficulty",
                            settings.last_bot_difficulty
                        )

                        if mode == MODE_BOT:
                            diff_name = difficulty.capitalize()
                            p2_name = f"Bot ({diff_name})"
                        elif mode == MODE_NETWORK:
                            server = menu.server
                            client = menu.client
                            if server:
                                p2_name = server.client_name or "Player 2"
                                p2_color = tuple(server.client_color)
                            elif client:
                                p1_name = client.host_name or "Host"
                                p1_color = tuple(client.host_color)
                                p2_name = settings.player_name
                                p2_color = settings.p2_color
                            # Не закрываем сервер/клиент!
                            menu.server = None
                            menu.client = None

                        game = Game(
                            screen=screen,
                            mode=mode,
                            game_mode=game_mode,
                            p1_color=p1_color,
                            p2_color=p2_color,
                            max_score=max_score,
                            bot_difficulty=difficulty,
                            network_server=server,
                            network_client=client,
                            p1_name=p1_name,
                            p2_name=p2_name,
                        )

        if game:
            game.update(dt)
        else:
            # Проверяем, не пришёл ли сигнал старта от хоста (клиент)
            net_start = menu.poll_network_start()
            if net_start is not None:
                mode = net_start["mode"]
                game_mode = net_start["game_mode"]
                max_score = net_start["max_score"]

                p1_color = settings.p1_color
                p2_color = settings.p2_color
                p1_name = settings.player_name
                p2_name = "Player 2"
                server = None
                client = menu.client

                if client:
                    p1_name = client.host_name or "Host"
                    p1_color = tuple(client.host_color)
                    p2_name = settings.player_name
                    p2_color = settings.p2_color
                    menu.client = None  # не закрываем

                game = Game(
                    screen=screen,
                    mode=mode,
                    game_mode=game_mode,
                    p1_color=p1_color,
                    p2_color=p2_color,
                    max_score=max_score,
                    bot_difficulty="medium",
                    network_server=server,
                    network_client=client,
                    p1_name=p1_name,
                    p2_name=p2_name,
                )

            menu.update(dt)

        if game:
            game.draw()
        else:
            menu.draw()

        pygame.display.flip()

    # Закрываем сеть в любом случае: раньше при выходе из сетевой
    # игры через крестик окна сервер/клиент не останавливались штатно.
    if game is not None:
        if game.network_server:
            try:
                game.network_server.stop()
            except Exception:
                pass
        if game.network_client:
            try:
                game.network_client.disconnect()
            except Exception:
                pass
    menu.cleanup()
    settings.save()
    pygame.quit()
    sys.exit()


if __name__ == "__main__":
    sys.exit(main())
