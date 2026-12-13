import base64
import json
import math
import mimetypes
import os
import re
import secrets
import sqlite3
import time
import uuid
from functools import wraps

import requests
from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
app.secret_key = os.environ.get("INTERIORAI_SECRET_KEY") or secrets.token_urlsafe(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("INTERIORAI_HTTPS") == "1"

COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
COMFY_API_KEY = os.environ.get("COMFY_API_KEY", "")
if os.environ.get("RENDER") and (not os.environ.get("COMFY_URL") or not COMFY_API_KEY):
    raise RuntimeError("Set COMFY_URL and COMFY_API_KEY before deploying the public site.")
COMFY_HEADERS = {"Authorization": f"Bearer {COMFY_API_KEY}"} if COMFY_API_KEY else {}
WORKFLOW_FILE = os.path.join(os.path.dirname(__file__), "interior_img2img.json")
DATA_DIRECTORY = os.environ.get("INTERIORAI_DATA_DIR", os.path.dirname(__file__))
os.makedirs(DATA_DIRECTORY, exist_ok=True)
DATABASE_FILE = os.path.join(DATA_DIRECTORY, "interiorai_projects.sqlite3")

ROOMS = {
    "Гостиная": "living room",
    "Спальня": "bedroom",
    "Кухня": "kitchen",
    "Ванная комната": "bathroom",
    "Рабочий кабинет": "home office",
    "Детская комната": "children's room",
}

COLORS = {
    "Светлые и натуральные": "light natural colors, beige and cream tones",
    "Тёплые оттенки": "warm colors, warm beige and wood tones",
    "Холодные оттенки": "cool colors, soft gray and blue tones",
    "Тёмные и контрастные": "dark contrasting colors, deep charcoal and black accents",
    "Нейтральные цвета": "neutral colors, balanced gray, beige and white",
    "Красные оттенки": "red and burgundy accents",
    "Зелёные и природные": "green and natural earth tones",
    "Синие оттенки": "blue and teal accents",
    "Чёрно-белая гамма": "black and white monochrome palette",
}

WALL_DESIGNS = {
    "ai": "Choose a wall finish that suits the selected style and color palette.",
    "keep": "Keep the original wall finish and color unchanged.",
    "paint": "Use painted walls and follow the selected colors.",
    "plain_wallpaper": "Use subtle plain wallpaper and follow the selected colors.",
    "floral_wallpaper": "Use tasteful floral wallpaper and follow the selected colors.",
    "geometric_wallpaper": "Use a tasteful geometric wallpaper pattern and follow the selected colors.",
    "textured_wallpaper": "Use elegant textured wallpaper and follow the selected colors.",
    "custom": "Use the user's custom wall finish, color, or pattern exactly as described.",
}

CURTAIN_DESIGNS = {
    "ai": "Choose curtains only when they suit the selected style.",
    "none": "Do not add curtains, drapes, blinds, or window coverings; leave windows unobstructed.",
    "sheer": "Add light sheer curtains in the selected or user-described color.",
    "linen": "Add linen curtains in the selected or user-described color.",
    "blackout": "Add blackout curtains in the selected or user-described color.",
    "custom": "Use curtains exactly as the user describes them.",
}

REQUEST_TERM_HINTS = [
    (r"(?:жиһазсыз|жиһаз\s+қоспа\w*|(?:алып\s+таста\w*|убер\w*|удал\w*|remove|delete).{0,24}(?:жиһаз\w*|мебел\w*|furniture)|без\s+мебел\w*|не\s+добав\w*\s+мебел\w*|no\s+furniture|without\s+furniture)", "no furniture"),
    (r"(?:пердесіз|перде\s+қоспа\w*|перде.{0,24}алып\s+таста\w*|(?:алып\s+таста\w*|убер\w*|удал\w*|remove|delete).{0,24}(?:перде\w*|штор\w*|занавес\w*|curtain\w*|drape\w*)|без\s+штор\w*|без\s+занавес\w*|no\s+curtains|without\s+curtains)", "no curtains"),
    (r"(?:қоспа\w*|не\s+добав\w*|don't\s+add|do\s+not\s+add)", "do not add"),
    (r"(?:қабырғ\w*|стен\w*|wall\w*)", "walls"),
    (r"(?:тұсқағаз\w*|обо\w*|wallpaper)", "wallpaper"),
    (r"(?:перде\w*|штор\w*|занавес\w*|curtain\w*|drape\w*)", "curtains"),
    (r"(?:жиһаз\w*|мебел\w*|furniture)", "furniture"),
    (r"(?:қызыл\w*|красн\w*|red\w*)", "red"),
    (r"(?:жасыл\w*|зелен\w*|green\w*)", "green"),
    (r"(?:көк\w*|син\w*|голуб\w*|blue\w*)", "blue"),
    (r"(?:сары\w*|желт\w*|yellow\w*)", "yellow"),
    (r"(?:ақ\w*|(?:^|\W)бел\w*|white\w*)", "white"),
    (r"(?:қара\w*|черн\w*|black\w*)", "black"),
    (r"(?:сұр\w*|сер\w*|gray\w*|grey\w*)", "gray"),
    (r"(?:беж\w*|beige\w*)", "beige"),
    (r"(?:ашық\w*|светл\w*|light\w*)", "light"),
    (r"(?:қою\w*|темн\w*|dark\w*)", "dark"),
    (r"(?:еден\w*|пол\w*|floor\w*)", "floor"),
    (r"(?:терез\w*|окн\w*|window\w*)", "windows"),
    (r"(?:төбе\w*|потол\w*|ceiling\w*)", "ceiling"),
    (r"(?:боя\w*|покрас\w*|paint\w*)", "paint"),
    (r"(?:сақта\w*|остав\w*|сохрани\w*|keep\w*|preserve\w*)", "keep/preserve"),
    (r"(?:қос(?!па)\w*|добав\w*|add\w*)", "add"),
    (r"(?:алып\s+таста\w*|убер\w*|удал\w*|remove\w*)", "remove"),
]


def interpret_design_request(text):
    if re.search(r"[ӘәҒғҚқҢңӨөҰұҮүҺһІі]", text):
        language = "Kazakh"
    elif re.search(r"[А-Яа-яЁё]", text):
        language = "Russian"
    else:
        language = "English"

    lowered = text.lower()
    hints = []

    for pattern, english_hint in REQUEST_TERM_HINTS:
        if re.search(pattern, lowered, flags=re.IGNORECASE) and english_hint not in hints:
            hints.append(english_hint)

    if "no curtains" in hints:
        hints = [hint for hint in hints if hint != "curtains"]

    if "no furniture" in hints:
        hints = [hint for hint in hints if hint != "furniture"]

    if "do not add" in hints:
        hints = [hint for hint in hints if hint != "add"]

    return language, hints


def init_database():
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                room TEXT NOT NULL,
                style TEXT NOT NULL,
                color TEXT NOT NULL,
                original_image BLOB NOT NULL,
                original_mime TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
        """)

        project_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(projects)")
        }

        if "user_id" not in project_columns:
            connection.execute("ALTER TABLE projects ADD COLUMN user_id INTEGER")

        optional_project_columns = {
            "room_width": "REAL",
            "room_length": "REAL",
            "room_height": "REAL",
            "budget": "INTEGER",
            "custom_color": "TEXT",
            "wall_choice": "TEXT",
            "wall_details": "TEXT",
            "curtain_choice": "TEXT",
            "curtain_details": "TEXT",
        }

        for column, column_type in optional_project_columns.items():
            if column not in project_columns:
                connection.execute(
                    f"ALTER TABLE projects ADD COLUMN {column} {column_type}"
                )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS project_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                image BLOB NOT NULL,
                image_mime TEXT NOT NULL,
                change_request TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
        """)


def data_url(mime_type, image_bytes):
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


init_database()


def login_required(view_function):
    @wraps(view_function)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "Сначала войди в аккаунт."}), 401
        return view_function(*args, **kwargs)

    return wrapped


@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))

    if not re.fullmatch(r"[A-Za-z0-9_-]{3,24}", username):
        return jsonify({
            "error": "Имя пользователя: 3–24 символа, латинские буквы, цифры, _ или -.",
        }), 400

    if len(password) < 10:
        return jsonify({"error": "Пароль должен содержать не меньше 10 символов."}), 400

    try:
        with sqlite3.connect(DATABASE_FILE) as connection:
            cursor = connection.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), int(time.time())),
            )
            user_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        return jsonify({"error": "Это имя пользователя уже занято."}), 409

    session.clear()
    session["user_id"] = user_id
    session["username"] = username

    return jsonify({"success": True, "username": username})


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))

    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.row_factory = sqlite3.Row
        user = connection.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Имя пользователя или пароль неверны."}), 401

    session.clear()
    session["user_id"] = user["id"]
    session["username"] = user["username"]

    return jsonify({"success": True, "username": user["username"]})


@app.route("/api/auth/me", methods=["GET"])
def current_user():
    if "user_id" not in session:
        return jsonify({"user": None})

    return jsonify({
        "user": {
            "id": session["user_id"],
            "username": session["username"],
        }
    })


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"success": True})


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/generate", methods=["POST"])
@login_required
def generate():
    try:
        if "photo" not in request.files:
            return jsonify({"error": "Загрузи фотографию комнаты."}), 400

        photo = request.files["photo"]

        if not photo.filename:
            return jsonify({"error": "Файл не выбран."}), 400

        if not photo.mimetype or not photo.mimetype.startswith("image/"):
            return jsonify({"error": "Нужен файл изображения."}), 400

        # Фотосурет байттарын бір рет оқып, ComfyUI мен жауапта қайта қолданамыз.
        photo_bytes = photo.read()

        if not photo_bytes:
            return jsonify({"error": "Фото пустое."}), 400

        if len(photo_bytes) > 12 * 1024 * 1024:
            return jsonify({"error": "Исходное фото должно быть не больше 12 МБ."}), 413

        # Жаңа нұсқа жасау кезінде браузер соңғы жасалған суретті жібереді.
        source_photo = request.files.get("source_photo")

        if source_photo and source_photo.filename:
            source_bytes = source_photo.read()
            source_filename = source_photo.filename
            source_mimetype = source_photo.mimetype or "image/png"

            if not source_bytes:
                return jsonify({"error": "Не удалось прочитать текущий вариант."}), 400

            if len(source_bytes) > 12 * 1024 * 1024:
                return jsonify({"error": "Текущий вариант должен быть не больше 12 МБ."}), 413
        else:
            source_bytes = photo_bytes
            source_filename = photo.filename
            source_mimetype = photo.mimetype

        change_request = request.form.get("change_request", "").strip()

        if len(change_request) > 500:
            return jsonify({"error": "Пожелание слишком длинное. Максимум — 500 символов."}), 400

        def read_number(field, label, minimum, maximum, optional=False, integer=False):
            raw_value = request.form.get(field, "").strip().replace(",", ".")

            if not raw_value and optional:
                return None

            if not raw_value:
                raise ValueError(f"Укажи значение: {label}.")

            try:
                number = float(raw_value)
            except ValueError:
                raise ValueError(f"Проверь значение поля: {label}.")

            if not math.isfinite(number) or number < minimum or number > maximum:
                raise ValueError(f"{label}: значение должно быть от {minimum} до {maximum}.")

            return int(number) if integer else number

        try:
            room_width = read_number("room_width", "ширина комнаты (м)", 1, 100)
            room_length = read_number("room_length", "длина комнаты (м)", 1, 100)
            room_height = read_number(
                "room_height", "высота потолка (м)", 1.5, 8, optional=True
            )
            budget = read_number(
                "budget", "бюджет (₸)", 1000, 1000000000, integer=True
            )
        except ValueError as validation_error:
            return jsonify({"error": str(validation_error)}), 400

        custom_color = request.form.get("custom_color", "").strip()[:100]
        wall_choice = request.form.get("wall_choice", "ai").strip()
        wall_details = request.form.get("wall_details", "").strip()[:160]
        curtain_choice = request.form.get("curtain_choice", "ai").strip()
        curtain_details = request.form.get("curtain_details", "").strip()[:160]

        if wall_choice not in WALL_DESIGNS:
            return jsonify({"error": "Выбери вариант отделки стен из списка."}), 400

        if curtain_choice not in CURTAIN_DESIGNS:
            return jsonify({"error": "Выбери вариант штор из списка."}), 400

        if wall_choice == "custom" and not wall_details:
            return jsonify({"error": "Опиши цвет или рисунок обоев/стен."}), 400

        if curtain_choice == "custom" and not curtain_details:
            return jsonify({"error": "Опиши желаемые шторы или укажи, что они не нужны."}), 400

        project_id = request.form.get("project_id", "").strip() or str(uuid.uuid4())
        project_name = request.form.get("project_name", "").strip()[:80]

        if not project_name:
            default_room = request.form.get("room", "Гостиная")
            project_name = f"{default_room} — {time.strftime('%d.%m.%Y %H:%M')}"

        with sqlite3.connect(DATABASE_FILE) as connection:
            existing_project = connection.execute(
                "SELECT id FROM projects WHERE id = ? AND user_id = ?",
                (project_id, session["user_id"]),
            ).fetchone()

        if request.form.get("project_id") and not existing_project:
            return jsonify({"error": "Проект не найден. Создай новый проект."}), 404

        room = request.form.get("room", "Гостиная")
        style = request.form.get("style", "Modern")
        color = request.form.get("color", "Светлые и натуральные")
        room_en = ROOMS.get(room, "living room")
        color_en = custom_color or COLORS.get(
            color, COLORS["Светлые и натуральные"]
        )

        prompt_text = (
            f"Photorealistic {room_en} interior design, "
            f"{style} interior style, {color_en}, "
            "professional architectural interior photography, "
            "realistic materials, beautiful lighting, "
            "high detail, preserve the original room structure, "
            "preserve walls, windows, doors and camera perspective. "
            "Follow the user's specific choices for wall finish and curtains "
            "before making general style decisions."
        )

        size_text = (
            f"Room dimensions: {room_width} meters wide and {room_length} meters long. "
        )

        if room_height is not None:
            size_text += f"Ceiling height: {room_height} meters. "

        prompt_text += size_text + (
            f"Plan a practical design within a budget of {budget} Kazakhstani tenge. "
            "Use cost-conscious materials. "
        )

        prompt_text += f"Wall finish preference: {WALL_DESIGNS[wall_choice]} "

        if wall_details:
            prompt_text += f"Wall color or pattern details from the user: {wall_details}. "

        prompt_text += f"Curtain preference: {CURTAIN_DESIGNS[curtain_choice]} "

        if curtain_details:
            prompt_text += f"Curtain details from the user: {curtain_details}. "

        if custom_color:
            prompt_text += f"Use this user-selected color palette: {custom_color}. "

        if change_request:
            language, english_hints = interpret_design_request(change_request)
            prompt_text += (
                f"The user's direct change request is written in {language}. "
                "Understand and follow the complete request in its original language. "
                "It has priority over general style suggestions: "
                f"{change_request}. "
            )

            if english_hints:
                prompt_text += (
                    "English equivalents of recognized design terms: "
                    + ", ".join(english_hints)
                    + ". "
                )

        with open(WORKFLOW_FILE, "r", encoding="utf-8") as workflow_file:
            workflow = json.load(workflow_file)

        required_nodes = ["7", "10", "12", "16"]

        for node in required_nodes:
            if node not in workflow:
                return jsonify({"error": f"В workflow отсутствует узел {node}."}), 500

        # Бұл теріс prompt-тағы түске қарсы сөздерді өшіреді.
        negative_inputs = workflow.get("11", {}).get("inputs", {})

        if isinstance(negative_inputs.get("text"), str):
            negative_inputs["text"] = re.sub(
                r"\b(?:color|colored)\b,?\s*",
                "",
                negative_inputs["text"],
                flags=re.IGNORECASE,
            )

            if curtain_choice == "none":
                negative_inputs["text"] += (
                    ", curtains, drapes, blinds, window coverings"
                )

        upload_response = requests.post(
            f"{COMFY_URL}/upload/image",
            files={"image": (source_filename, source_bytes, source_mimetype)},
            data={"type": "input", "overwrite": "true"},
            headers=COMFY_HEADERS,
            timeout=60,
        )
        upload_response.raise_for_status()
        uploaded_name = upload_response.json()["name"]

        workflow["16"]["inputs"]["image"] = uploaded_name
        workflow["10"]["inputs"]["text"] = prompt_text
        workflow["12"]["inputs"]["seed"] = uuid.uuid4().int % (2**32)

        queue_response = requests.post(
            f"{COMFY_URL}/prompt",
            json={"prompt": workflow, "client_id": str(uuid.uuid4())},
            headers=COMFY_HEADERS,
            timeout=60,
        )
        queue_response.raise_for_status()
        prompt_id = queue_response.json()["prompt_id"]

        deadline = time.time() + 300
        output_image = None

        while time.time() < deadline:
            history_response = requests.get(
                f"{COMFY_URL}/history/{prompt_id}", headers=COMFY_HEADERS, timeout=30
            )
            history_response.raise_for_status()
            job = history_response.json().get(prompt_id)

            if job and job.get("status", {}).get("completed"):
                images = job.get("outputs", {}).get("7", {}).get("images", [])

                if not images:
                    raise RuntimeError(
                        "Генерация завершилась, но изображение не найдено."
                    )

                output_image = images[0]
                break

            time.sleep(2)

        if not output_image:
            return jsonify({
                "error": "Время ожидания генерации истекло. Попробуй ещё раз."
            }), 504

        image_response = requests.get(
            f"{COMFY_URL}/view",
            params={
                "filename": output_image["filename"],
                "subfolder": output_image.get("subfolder", ""),
                "type": output_image.get("type", "output"),
            },
            headers=COMFY_HEADERS,
            timeout=60,
        )
        image_response.raise_for_status()

        output_mime = (
            mimetypes.guess_type(output_image["filename"])[0] or "image/png"
        )
        now = int(time.time())

        with sqlite3.connect(DATABASE_FILE) as connection:
            connection.execute("PRAGMA foreign_keys = ON")

            if existing_project:
                connection.execute(
                    """UPDATE projects SET name=?, room=?, style=?, color=?,
                       room_width=?, room_length=?, room_height=?, budget=?,
                       custom_color=?, wall_choice=?, wall_details=?,
                       curtain_choice=?, curtain_details=?, updated_at=?
                       WHERE id=? AND user_id=?""",
                    (
                        project_name,
                        room,
                        style,
                        color,
                        room_width,
                        room_length,
                        room_height,
                        budget,
                        custom_color,
                        wall_choice,
                        wall_details,
                        curtain_choice,
                        curtain_details,
                        now,
                        project_id,
                        session["user_id"],
                    ),
                )
            else:
                connection.execute(
                    """INSERT INTO projects
                       (id, user_id, name, room, style, color, room_width,
                        room_length, room_height, budget, custom_color,
                        wall_choice, wall_details, curtain_choice, curtain_details,
                        original_image, original_mime, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        project_id,
                        session["user_id"],
                        project_name,
                        room,
                        style,
                        color,
                        room_width,
                        room_length,
                        room_height,
                        budget,
                        custom_color,
                        wall_choice,
                        wall_details,
                        curtain_choice,
                        curtain_details,
                        photo_bytes,
                        photo.mimetype,
                        now,
                        now,
                    ),
                )

            connection.execute(
                """INSERT INTO project_versions
                   (project_id, image, image_mime, change_request, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (project_id, image_response.content, output_mime, change_request, now),
            )

            connection.execute(
                """DELETE FROM project_versions
                   WHERE project_id = ? AND id NOT IN (
                       SELECT id FROM project_versions
                       WHERE project_id = ? ORDER BY id DESC LIMIT 5
                   )""",
                (project_id, project_id),
            )

        return jsonify({
            "success": True,
            "project_id": project_id,
            "project_name": project_name,
            "before": data_url(photo.mimetype, photo_bytes),
            "image": data_url(output_mime, image_response.content),
        })

    except requests.ConnectionError:
        return jsonify({
            "error": "Не удалось подключиться к ComfyUI. Проверь, запущен ли сервер на порту 8188."
        }), 503

    except requests.RequestException as error:
        return jsonify({"error": f"Ошибка соединения с ComfyUI: {error}"}), 502

    except Exception as error:
        app.logger.exception("Generation error")
        return jsonify({"error": str(error)}), 500


@app.route("/api/projects", methods=["GET"])
@login_required
def list_projects():
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """SELECT p.id, p.name, p.room, p.updated_at,
                      COUNT(v.id) AS version_count
               FROM projects p LEFT JOIN project_versions v ON v.project_id = p.id
               WHERE p.user_id = ?
               GROUP BY p.id ORDER BY p.updated_at DESC""",
            (session["user_id"],),
        ).fetchall()

    return jsonify({"projects": [dict(row) for row in rows]})


@app.route("/api/projects/<project_id>/save", methods=["POST"])
@login_required
def save_project(project_id):
    data = request.get_json(silent=True) or {}
    project_name = str(data.get("name", "")).strip()[:80]

    if not project_name:
        return jsonify({
            "error": "Введите название проекта перед сохранением."
        }), 400

    with sqlite3.connect(DATABASE_FILE) as connection:
        cursor = connection.execute(
            "UPDATE projects SET name = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (project_name, int(time.time()), project_id, session["user_id"]),
        )

        if cursor.rowcount == 0:
            return jsonify({"error": "Проект не найден."}), 404

    return jsonify({"success": True, "name": project_name})


@app.route("/api/projects/<project_id>", methods=["GET"])
@login_required
def get_project(project_id):
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.row_factory = sqlite3.Row
        project = connection.execute(
            "SELECT * FROM projects WHERE id = ? AND user_id = ?",
            (project_id, session["user_id"]),
        ).fetchone()

        if not project:
            return jsonify({"error": "Проект не найден."}), 404

        versions = connection.execute(
            """SELECT image, image_mime, change_request, created_at
               FROM project_versions WHERE project_id = ? ORDER BY id DESC""",
            (project_id,),
        ).fetchall()

    return jsonify({
        "project": {
            "id": project["id"],
            "name": project["name"],
            "room": project["room"],
            "style": project["style"],
            "color": project["color"],
            "room_width": project["room_width"],
            "room_length": project["room_length"],
            "room_height": project["room_height"],
            "budget": project["budget"],
            "custom_color": project["custom_color"],
            "wall_choice": project["wall_choice"],
            "wall_details": project["wall_details"],
            "curtain_choice": project["curtain_choice"],
            "curtain_details": project["curtain_details"],
            "before": data_url(
                project["original_mime"], project["original_image"]
            ),
            "versions": [
                {
                    "image": data_url(version["image_mime"], version["image"]),
                    "change_request": version["change_request"],
                    "created_at": version["created_at"],
                }
                for version in versions
            ],
        }
    })


@app.errorhandler(413)
def file_too_large(_error):
    return jsonify({
        "error": "Фотография слишком большая. Максимальный размер одного изображения — 12 МБ."
    }), 413


if __name__ == "__main__":
    app.run(debug=True, use_reloader=False)