# settings.py — Константы, конфиг, сохранение/загрузка
import copy
import json
import os
import sys
import tempfile

APP_NAME = "botyarapong"
DEFAULT_VERSION = "1.0.1"


# === ПУТИ ===
def get_resource_base_dir():
    """Базовая директория ресурсов (обычный запуск и PyInstaller/frozen)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts):
    """Абсолютный путь к ресурсу внутри проекта или собранного бандла."""
    return os.path.join(get_resource_base_dir(), *parts)


def get_app_version():
    """Версия приложения (из файла VERSION в сборке или по умолчанию)."""
    version_file = resource_path("VERSION")
    try:
        if os.path.isfile(version_file):
            with open(version_file, "r", encoding="utf-8") as f:
                ver = f.read().strip().lstrip("v")
            if ver:
                return ver
    except OSError:
        pass
    return DEFAULT_VERSION


def get_config_dir(app_name=APP_NAME):
    """Директория конфигураций ОС (Linux/macOS/Windows)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", "").strip()
        if not base:
            base = os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, app_name)

    if sys.platform == "darwin":
        return os.path.join(
            os.path.expanduser("~"), "Library", "Application Support", app_name
        )

    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg and os.path.isabs(xdg):
        base = xdg
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, app_name)


def _get_legacy_settings_file():
    """Старый путь сохранения (saves/settings.json рядом с проектом/exe)."""
    if getattr(sys, "frozen", False):
        legacy_base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        legacy_base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(legacy_base, "saves", "settings.json")


BASE_DIR = get_resource_base_dir()
APP_VERSION = get_app_version()
CONFIG_DIR = get_config_dir()
SAVES_DIR = CONFIG_DIR  # Алиас для обратной совместимости
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

# === ЗНАЧЕНИЯ ПО УМОЛЧАНИЮ ===
DEFAULT_SETTINGS = {
    "resolution": [1280, 720],
    "fullscreen": True,
    "borderless": False,
    "player_name": "Player",
    "p1_color": [0, 150, 255],
    "p2_color": [255, 70, 70],
    "bg_effects": True,
    "language": "en",
    "last_max_score": 7,
    "last_game_mode": "normal",
    "last_bot_difficulty": "medium",
}

# === ИГРОВЫЕ КОНСТАНТЫ (относительные, 0.0 - 1.0) ===
FIELD_ASPECT = 16 / 9

PADDLE_WIDTH_REL = 0.015
PADDLE_HEIGHT_REL = 0.15
PADDLE_OFFSET_REL = 0.03
PADDLE_SPEED_REL = 0.7

BALL_SIZE_REL = 0.018
BALL_SPEED_REL = 0.5
BALL_MAX_SPEED_REL = 1.2
BALL_SPEED_INCREMENT = 1.03

POWERUP_SPAWN_MIN = 5.0
POWERUP_SPAWN_MAX = 15.0
POWERUP_SIZE_REL = 0.025
POWERUP_ATTRACT_RADIUS_REL = 0.15
POWERUP_ATTRACT_SPEED_REL = 0.3
POWERUP_NO_SPAWN_TIME = 3.0
MAX_POWERUPS_ON_FIELD = 2

# Цвета
COLOR_WHITE = (255, 255, 255)
COLOR_BLACK = (0, 0, 0)
COLOR_GRAY = (100, 100, 100)
COLOR_DARK_GRAY = (40, 40, 40)
COLOR_LIGHT_GRAY = (180, 180, 180)
COLOR_GREEN = (0, 255, 100)
COLOR_RED = (255, 50, 50)
COLOR_YELLOW = (255, 255, 0)
COLOR_CYAN = (0, 255, 255)
COLOR_MAGENTA = (255, 0, 255)
COLOR_ORANGE = (255, 165, 0)
COLOR_BLUE = (0, 100, 255)
COLOR_PURPLE = (150, 0, 255)

COLOR_PALETTE = [
    (255, 50, 50),
    (255, 100, 50),
    (255, 200, 50),
    (50, 255, 50),
    (50, 255, 200),
    (50, 200, 255),
    (50, 100, 255),
    (150, 50, 255),
    (255, 50, 200),
    (255, 255, 255),
    (200, 200, 200),
    (255, 150, 150),
    (150, 255, 150),
    (150, 150, 255),
    (255, 255, 150),
    (255, 150, 255),
]

FONT_NAME = None
BUTTON_HEIGHT_REL = 0.06
BUTTON_WIDTH_REL = 0.25
MENU_SPACING_REL = 0.02

STATE_MAIN_MENU = "main_menu"
STATE_SETTINGS = "settings"
STATE_COLOR_SELECT = "color_select"
STATE_MODE_SELECT = "mode_select"
STATE_GAME_SETUP = "game_setup"
STATE_BOT_DIFFICULTY = "bot_difficulty"
STATE_NETWORK_MENU = "network_menu"
STATE_NETWORK_LOBBY = "network_lobby"
STATE_GAME = "game"
STATE_COUNTDOWN = "countdown"
STATE_PAUSED = "paused"
STATE_GAME_OVER = "game_over"

MODE_LOCAL = "local"
MODE_BOT = "bot"
MODE_NETWORK = "network"

POWERUP_CATEGORIES = {
    "paddle": [
        "magnet", "shield_tower", "sticky", "teleport", "phantom",
        "clone", "laser_sight", "power_ram", "titan", "electro_shield"
    ],
    "ball": [
        "fireball", "multifruit", "chaos_sphere", "heavy_ball", "stealth_ball",
        "ghost", "bomb", "ice_ball", "homing", "snail"
    ],
    "field": [
        "black_hole", "portals", "inversion", "earthquake", "mini_gravity",
        "speed_plates", "base_shield", "mirror_labyrinth"
    ]
}

POWERUP_DURATIONS = {
    "magnet": 8, "shield_tower": 10, "sticky": 8, "teleport": 0,
    "phantom": 7, "clone": 10, "laser_sight": 12, "power_ram": 0,
    "titan": 8, "electro_shield": 6, "fireball": 0, "multifruit": 10,
    "chaos_sphere": 5, "heavy_ball": 8, "stealth_ball": 7, "ghost": 0,
    "bomb": 0, "ice_ball": 6, "homing": 8, "snail": 4,
    "black_hole": 6, "portals": 10, "inversion": 5, "earthquake": 4,
    "mini_gravity": 8, "speed_plates": 10, "base_shield": 0,
    "mirror_labyrinth": 12,
}

POWERUP_COLORS = {
    "magnet": (200, 0, 0), "shield_tower": (0, 200, 200),
    "sticky": (200, 200, 0), "teleport": (150, 0, 255),
    "phantom": (100, 100, 100), "clone": (0, 200, 100),
    "laser_sight": (255, 0, 0), "power_ram": (255, 150, 0),
    "titan": (150, 150, 150), "electro_shield": (0, 150, 255),
    "fireball": (255, 100, 0), "multifruit": (0, 255, 0),
    "chaos_sphere": (255, 0, 255), "heavy_ball": (100, 80, 60),
    "stealth_ball": (50, 50, 50), "ghost": (200, 200, 255),
    "bomb": (255, 50, 0), "ice_ball": (150, 220, 255),
    "homing": (255, 200, 0), "snail": (100, 200, 100),
    "black_hole": (30, 0, 50), "portals": (0, 100, 255),
    "inversion": (255, 0, 100), "earthquake": (150, 100, 50),
    "mini_gravity": (100, 0, 200), "speed_plates": (255, 255, 0),
    "base_shield": (0, 255, 200), "mirror_labyrinth": (200, 200, 200),
}

POWERUP_NAMES = {
    "magnet": "Магнит", "shield_tower": "Щит-Небоскрёб",
    "sticky": "Липучка", "teleport": "Телепорт",
    "phantom": "Фантом", "clone": "Двойник",
    "laser_sight": "Лазерный прицел", "power_ram": "Силовой таран",
    "titan": "Титан", "electro_shield": "Электро-щит",
    "fireball": "Фаербол", "multifruit": "Мультифрукт",
    "chaos_sphere": "Хаос-сфера", "heavy_ball": "Тяжёлый шар",
    "stealth_ball": "Стелс-мяч", "ghost": "Призрак",
    "bomb": "Бомба", "ice_ball": "Ледяной мяч",
    "homing": "Самоходка", "snail": "Улитка",
    "black_hole": "Чёрная дыра", "portals": "Порталы",
    "inversion": "Инверсия", "earthquake": "Землетрясение",
    "mini_gravity": "Мини-гравитация", "speed_plates": "Ускоряющие плиты",
    "base_shield": "Щит базы", "mirror_labyrinth": "Зеркальный лабиринт",
}

# Текстовые иконки вместо эмодзи (для меню)
TEXT_ICONS = {
    "play": "[>]",
    "settings": "[=]",
    "colors": "[#]",
    "exit": "[X]",
    "local": "[2P]",
    "bot": "[AI]",
    "network": "[N]",
    "back": "<-",
    "disconnect": "[DC]",
}


class Settings:
    """Менеджер настроек с сохранением/загрузкой в папку конфигов ОС"""

    def __init__(self, settings_file=None, legacy_settings_file=None):
        self.settings_file = settings_file or SETTINGS_FILE
        if settings_file is None and legacy_settings_file is None:
            self._legacy_settings_file = _get_legacy_settings_file()
        else:
            self._legacy_settings_file = legacy_settings_file
        self.data = copy.deepcopy(DEFAULT_SETTINGS)
        self.load()

    def _read_file(self, path):
        with open(path, 'r', encoding='utf-8') as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for key, value in saved.items():
                if key in self.data:
                    self.data[key] = value
            self._sanitize()
            return True
        return False

    def _sanitize(self):
        """Отсечь значения с неверными типами из повреждённого конфига.

        Раньше ``{"resolution": "bad"}`` или ``{"last_max_score": "x"}``
        загружались как есть и роняли игру уже в create_screen()
        ('size must be two numbers') или при clamp'е.
        """
        data = self.data
        for key, default in DEFAULT_SETTINGS.items():
            value = data.get(key, default)
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    data[key] = default
            elif isinstance(default, int):
                if isinstance(value, bool) or not isinstance(value, int):
                    data[key] = default
            elif isinstance(default, str):
                if not isinstance(value, str):
                    data[key] = default
            elif isinstance(default, list):
                if not isinstance(value, list):
                    data[key] = copy.deepcopy(default)

        def _valid_color(value):
            return (isinstance(value, list) and len(value) == 3 and
                    all(isinstance(c, int) and not isinstance(c, bool)
                        and 0 <= c <= 255 for c in value))

        for key in ("p1_color", "p2_color"):
            if not _valid_color(data.get(key)):
                data[key] = list(DEFAULT_SETTINGS[key])

        res = data.get("resolution")
        if (not isinstance(res, list) or len(res) != 2 or
                any(isinstance(v, bool) or not isinstance(v, int)
                    or not (160 <= v <= 7680) for v in res)):
            data["resolution"] = list(DEFAULT_SETTINGS["resolution"])

        data["last_max_score"] = max(
            1, min(21, data["last_max_score"]))

        if data.get("last_game_mode") not in ("normal", "powerups"):
            data["last_game_mode"] = DEFAULT_SETTINGS["last_game_mode"]
        if data.get("last_bot_difficulty") not in ("easy", "medium", "hard"):
            data["last_bot_difficulty"] = \
                DEFAULT_SETTINGS["last_bot_difficulty"]
        if data.get("language") not in ("en", "ru"):
            data["language"] = DEFAULT_SETTINGS["language"]

        name = str(data.get("player_name") or "").strip()
        data["player_name"] = name[:20] or DEFAULT_SETTINGS["player_name"]

    def load(self):
        try:
            if os.path.isfile(self.settings_file):
                try:
                    if self._read_file(self.settings_file):
                        return
                except (json.JSONDecodeError, IOError, OSError):
                    pass  # пробуем легаси ниже
            if (self._legacy_settings_file and
                    os.path.abspath(self._legacy_settings_file) !=
                    os.path.abspath(self.settings_file) and
                    os.path.isfile(self._legacy_settings_file)):
                try:
                    if self._read_file(self._legacy_settings_file):
                        self.save()
                except (json.JSONDecodeError, IOError, OSError):
                    pass
        except (json.JSONDecodeError, IOError, OSError):
            pass

    def save(self):
        tmp_path = None
        try:
            config_dir = os.path.dirname(os.path.abspath(self.settings_file))
            if config_dir:
                os.makedirs(config_dir, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode='w',
                encoding='utf-8',
                dir=config_dir,
                prefix='.settings_',
                suffix='.tmp',
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                json.dump(self.data, tmp, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self.settings_file)
        except (IOError, OSError) as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            if sys.stderr:
                print(f"Ошибка сохранения настроек: {e}", file=sys.stderr)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    @property
    def resolution(self):
        return tuple(self.data["resolution"])

    @resolution.setter
    def resolution(self, value):
        self.data["resolution"] = list(value)

    @property
    def fullscreen(self):
        return self.data["fullscreen"]

    @fullscreen.setter
    def fullscreen(self, value):
        self.data["fullscreen"] = value

    @property
    def p1_color(self):
        return tuple(self.data["p1_color"])

    @p1_color.setter
    def p1_color(self, value):
        self.data["p1_color"] = list(value)

    @property
    def p2_color(self):
        return tuple(self.data["p2_color"])

    @p2_color.setter
    def p2_color(self, value):
        self.data["p2_color"] = list(value)

    @property
    def player_name(self):
        return self.data["player_name"]

    @player_name.setter
    def player_name(self, value):
        self.data["player_name"] = value[:20]

    @property
    def last_max_score(self):
        return self.data["last_max_score"]

    @last_max_score.setter
    def last_max_score(self, value):
        self.data["last_max_score"] = max(1, min(21, value))

    @property
    def last_game_mode(self):
        return self.data["last_game_mode"]

    @last_game_mode.setter
    def last_game_mode(self, value):
        self.data["last_game_mode"] = value

    @property
    def last_bot_difficulty(self):
        return self.data["last_bot_difficulty"]

    @last_bot_difficulty.setter
    def last_bot_difficulty(self, value):
        self.data["last_bot_difficulty"] = value

    @property
    def bg_effects(self):
        return self.data["bg_effects"]

    @bg_effects.setter
    def bg_effects(self, value):
        self.data["bg_effects"] = bool(value)

    def get_field_rect(self, screen_w, screen_h):
        target_aspect = FIELD_ASPECT
        screen_aspect = screen_w / screen_h

        if screen_aspect > target_aspect:
            field_h = screen_h
            field_w = int(field_h * target_aspect)
        else:
            field_w = screen_w
            field_h = int(field_w / target_aspect)

        # Уменьшаем поле, чтобы оставить место для счёта сверху
        margin_top = max(60, int(screen_h * 0.08))
        margin_bottom = max(10, int(screen_h * 0.02))
        max_field_h = screen_h - margin_top - margin_bottom

        if field_h > max_field_h:
            field_h = max_field_h
            field_w = int(field_h * target_aspect)

        field_x = (screen_w - field_w) // 2
        field_y = margin_top + (max_field_h - field_h) // 2

        return (field_x, field_y, field_w, field_h)


settings = Settings()
