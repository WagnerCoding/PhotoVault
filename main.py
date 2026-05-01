"""
PhotoVault - Self-hosted photo storage with browser and mobile access.
"""

import json
import os
import re
import hashlib
import logging
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image, ExifTags
from pillow_heif import register_heif_opener

# HEIF/HEIC support for iPhone photos
register_heif_opener()

_BASE = Path(__file__).parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(_BASE / "data")))
PHOTOS_DIR = Path(os.environ.get("PHOTOS_DIR", str(_BASE / "photos")))
THUMBS_DIR = Path(os.environ.get("THUMBS_DIR", str(_BASE / "thumbnails")))
DB_FILE = DATA_DIR / "photovault.db"
JWT_SECRET_FILE = DATA_DIR / ".jwt_secret"

for d in [DATA_DIR, PHOTOS_DIR, THUMBS_DIR]:
    d.mkdir(parents=True, exist_ok=True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("PhotoVault")

# ── Auth ────────────────────────────────────────────────────────────────

try:
    from jose import jwt, JWTError
except ImportError:
    from python_jose import jwt, JWTError

import bcrypt

JWT_ALGORITHM = "HS256"
JWT_EXPIRY_HOURS = 72


def _load_jwt_secret() -> str:
    if JWT_SECRET_FILE.exists():
        return JWT_SECRET_FILE.read_text().strip()
    secret = uuid.uuid4().hex + uuid.uuid4().hex
    JWT_SECRET_FILE.write_text(secret)
    return secret


JWT_SECRET = _load_jwt_secret()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_token(user_id: int, username: str, role: str = "user") -> str:
    from datetime import timedelta
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "exp": datetime.utcnow() + timedelta(hours=JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        return {}


def get_current_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        payload = decode_token(auth[7:])
        if payload and "sub" in payload:
            db = load_db()
            user_id = int(payload["sub"])
            for u in db["users"]:
                if u["id"] == user_id:
                    return u
    raise HTTPException(status_code=401, detail="Not authenticated")


def get_admin_user(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# ── Database ────────────────────────────────────────────────────────────

def load_db():
    if DB_FILE.exists():
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "users": [], "photos": [], "albums": [],
        "next_user_id": 1, "next_photo_id": 1, "next_album_id": 1,
    }


def save_db(db):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2, ensure_ascii=False)


# ── Image Processing ────────────────────────────────────────────────────

THUMB_SIZES = {
    "sm": (300, 300),
    "md": (800, 800),
    "lg": (1920, 1920),
}


def generate_thumbnails(photo_path: Path, photo_id: int):
    """Generate small/medium/large thumbnails for a photo."""
    try:
        img = Image.open(photo_path)
        # Fix EXIF rotation
        img = fix_exif_rotation(img)
        # Convert HEIF/HEIC to JPEG for thumbnails
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")

        for size_name, (max_w, max_h) in THUMB_SIZES.items():
            thumb_dir = THUMBS_DIR / size_name
            thumb_dir.mkdir(parents=True, exist_ok=True)
            thumb_path = thumb_dir / f"{photo_id}.webp"
            if thumb_path.exists():
                continue
            img_copy = img.copy()
            img_copy.thumbnail((max_w, max_h), Image.LANCZOS)
            img_copy.save(thumb_path, "WEBP", quality=85)
            logger.info(f"Generated {size_name} thumbnail for photo {photo_id}")

        img.close()
    except Exception as e:
        logger.error(f"Thumbnail generation failed for {photo_path}: {e}")


def fix_exif_rotation(img: Image.Image) -> Image.Image:
    """Fix image orientation based on EXIF data."""
    try:
        exif = img.getexif()
        if not exif:
            return img
        orientation_key = None
        for key, val in ExifTags.TAGS.items():
            if val == "Orientation":
                orientation_key = key
                break
        if orientation_key is None or orientation_key not in exif:
            return img
        orientation = exif[orientation_key]
        if orientation == 2:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        elif orientation == 3:
            img = img.transpose(Image.ROTATE_180)
        elif orientation == 4:
            img = img.transpose(Image.FLIP_TOP_BOTTOM)
        elif orientation == 5:
            img = img.transpose(Image.ROTATE_270).transpose(Image.FLIP_LEFT_RIGHT)
        elif orientation == 6:
            img = img.transpose(Image.ROTATE_270)
        elif orientation == 7:
            img = img.transpose(Image.ROTATE_90).transpose(Image.FLIP_LEFT_RIGHT)
        elif orientation == 8:
            img = img.transpose(Image.ROTATE_90)
    except Exception:
        pass
    return img


def extract_exif(photo_path: Path) -> dict:
    """Extract useful EXIF data from a photo."""
    exif_data = {}
    try:
        img = Image.open(photo_path)
        raw_exif = img.getexif()
        if not raw_exif:
            return exif_data

        wanted = {
            "Make": None, "Model": None, "DateTime": None,
            "LensModel": None, "FocalLength": None,
            "ExposureTime": None, "FNumber": None, "ISO": None,
            "ImageWidth": None, "ImageLength": None,
            "GPSInfo": None, "Software": None,
        }

        for tag_id, value in raw_exif.items():
            tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
            if tag_name in wanted:
                if isinstance(value, bytes):
                    try:
                        value = value.decode("utf-8", errors="replace").strip("\x00")
                    except Exception:
                        value = str(value)
                exif_data[tag_name] = str(value)

        # Try to get GPS coordinates
        if "GPSInfo" in raw_exif:
            gps_info = {}
            for key, val in raw_exif.get_ifd(ExifTags.GPSINFO).items():
                gps_tag = ExifTags.GPSTAGS.get(key, key)
                gps_info[gps_tag] = val
            if "GPSLatitude" in gps_info and "GPSLatitudeRef" in gps_info:
                lat = float(gps_info["GPSLatitude"][0]) + float(gps_info["GPSLatitude"][1]) / 60 + float(gps_info["GPSLatitude"][2]) / 3600
                if gps_info["GPSLatitudeRef"] == "S":
                    lat = -lat
                lon = float(gps_info["GPSLongitude"][0]) + float(gps_info["GPSLongitude"][1]) / 60 + float(gps_info["GPSLongitude"][2]) / 3600
                if gps_info["GPSLongitudeRef"] == "W":
                    lon = -lon
                exif_data["latitude"] = round(lat, 6)
                exif_data["longitude"] = round(lon, 6)

        img.close()
    except Exception as e:
        logger.error(f"EXIF extraction failed for {photo_path}: {e}")
    return exif_data


def get_file_hash(path: Path) -> str:
    """SHA-256 hash of file for deduplication."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_date_taken(exif_data: dict, file_mtime: float) -> str:
    """Get date taken from EXIF or file modification time."""
    dt_str = exif_data.get("DateTime", "")
    if dt_str:
        try:
            # Common format: "2024:01:15 14:30:00"
            dt_str = dt_str.replace(":", "-", 2).replace(":", "-", 1)
            return dt_str
        except Exception:
            pass
    return datetime.fromtimestamp(file_mtime).isoformat()


# ── FastAPI App ─────────────────────────────────────────────────────────

app = FastAPI(title="PhotoVault", version="1.0.0")


@app.get("/api/status")
def status():
    db = load_db()
    return {
        "status": "running",
        "photo_count": len(db.get("photos", [])),
        "album_count": len(db.get("albums", [])),
        "user_count": len(db.get("users", [])),
        "version": "1.0",
    }


# ── Auth Endpoints ──────────────────────────────────────────────────────

@app.post("/api/auth/register")
async def register(request: Request):
    body = await request.json()
    username = body.get("username", "").strip().lower()
    password = body.get("password", "")
    email = body.get("email", "").strip().lower()
    display_name = body.get("display_name", username)

    if not username or not password:
        return {"error": "Username and password are required"}
    if len(username) < 2:
        return {"error": "Username must be at least 2 characters"}
    if len(password) < 6:
        return {"error": "Password must be at least 6 characters"}

    db = load_db()
    for u in db["users"]:
        if u["username"] == username:
            return {"error": "Username already taken"}
        if email and u.get("email") == email:
            return {"error": "Email already registered"}

    role = "admin" if len(db["users"]) == 0 else "user"
    user = {
        "id": db["next_user_id"],
        "username": username,
        "email": email or "",
        "display_name": display_name,
        "password_hash": hash_password(password),
        "role": role,
        "created_at": datetime.now().isoformat(),
        "last_login": datetime.now().isoformat(),
    }
    db["users"].append(user)
    db["next_user_id"] += 1
    save_db(db)

    # Create user's photo directory
    user_dir = PHOTOS_DIR / str(user["id"])
    user_dir.mkdir(parents=True, exist_ok=True)

    token = create_token(user["id"], user["username"], user["role"])
    logger.info(f"New user registered: {username} (role={role})")
    return {
        "token": token,
        "user": {
            "id": user["id"], "username": user["username"],
            "display_name": user.get("display_name", username),
            "email": user.get("email", ""), "role": user["role"],
        },
    }


@app.post("/api/auth/login")
async def login(request: Request):
    body = await request.json()
    username = body.get("username", "").strip().lower()
    password = body.get("password", "")

    db = load_db()
    for u in db.get("users", []):
        if u["username"] == username:
            if verify_password(password, u["password_hash"]):
                u["last_login"] = datetime.now().isoformat()
                save_db(db)
                token = create_token(u["id"], u["username"], u["role"])
                return {
                    "token": token,
                    "user": {
                        "id": u["id"], "username": u["username"],
                        "display_name": u.get("display_name", u["username"]),
                        "email": u.get("email", ""), "role": u["role"],
                    },
                }
            return {"error": "Invalid password"}
    return {"error": "User not found"}


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(get_current_user)):
    return {
        "id": user["id"], "username": user["username"],
        "display_name": user.get("display_name", user["username"]),
        "email": user.get("email", ""), "role": user["role"],
    }


@app.post("/api/auth/change-password")
async def change_password(request: Request, user: dict = Depends(get_current_user)):
    body = await request.json()
    db = load_db()
    for u in db["users"]:
        if u["id"] == user["id"]:
            if not verify_password(body.get("old_password", ""), u["password_hash"]):
                return {"error": "Current password is incorrect"}
            if len(body.get("new_password", "")) < 6:
                return {"error": "New password must be at least 6 characters"}
            u["password_hash"] = hash_password(body["new_password"])
            save_db(db)
            return {"status": "ok"}
    return {"error": "User not found"}


@app.patch("/api/auth/profile")
async def update_profile(request: Request, user: dict = Depends(get_current_user)):
    body = await request.json()
    db = load_db()
    for u in db["users"]:
        if u["id"] == user["id"]:
            if "display_name" in body:
                u["display_name"] = body["display_name"]
            if "email" in body:
                u["email"] = body["email"]
            save_db(db)
            return {"status": "ok"}
    return {"error": "User not found"}


# ── Admin ───────────────────────────────────────────────────────────────

@app.get("/api/admin/users")
def admin_list_users(admin: dict = Depends(get_admin_user)):
    db = load_db()
    return [{
        "id": u["id"], "username": u["username"],
        "display_name": u.get("display_name", u["username"]),
        "email": u.get("email", ""), "role": u["role"],
        "created_at": u.get("created_at", ""),
        "last_login": u.get("last_login", ""),
        "photo_count": sum(1 for p in db["photos"] if p.get("user_id") == u["id"]),
        "storage_mb": round(
            sum(p.get("file_size", 0) for p in db["photos"] if p.get("user_id") == u["id"]) / 1048576, 1
        ),
    } for u in db["users"]]


@app.patch("/api/admin/users/{user_id}")
async def admin_update_user(user_id: int, request: Request, admin: dict = Depends(get_admin_user)):
    body = await request.json()
    db = load_db()
    for u in db["users"]:
        if u["id"] == user_id:
            if "role" in body and body["role"] in ("admin", "user"):
                u["role"] = body["role"]
            if "display_name" in body:
                u["display_name"] = body["display_name"]
            save_db(db)
            return {"status": "ok"}
    return {"error": "User not found"}


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, admin: dict = Depends(get_admin_user)):
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    db = load_db()
    # Delete user's photo files
    user_photo_dir = PHOTOS_DIR / str(user_id)
    if user_photo_dir.exists():
        shutil.rmtree(user_photo_dir, ignore_errors=True)
    # Remove thumbnails
    for size_dir in THUMBS_DIR.iterdir():
        thumb = size_dir / f"{user_id}_*.webp"
        # Clean up in photo records
    db["photos"] = [p for p in db["photos"] if p.get("user_id") != user_id]
    db["users"] = [u for u in db["users"] if u["id"] != user_id]
    save_db(db)
    return {"status": "ok"}


# ── Photo Upload ────────────────────────────────────────────────────────

ACCEPTED_TYPES = {
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/tiff",
    "image/bmp", "image/heic", "image/heif", "image/avif",
}
ACCEPTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tiff", ".tif", ".bmp", ".heic", ".heif", ".avif"}


@app.post("/api/photos/upload")
async def upload_photos(
    files: list[UploadFile] = File(...),
    album: Optional[str] = Form(None),
    user: dict = Depends(get_current_user),
):
    """Upload one or more photos. Mobile-friendly multipart form."""
    db = load_db()
    user_dir = PHOTOS_DIR / str(user["id"])
    user_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for file in files:
        # Validate
        ext = Path(file.filename or "").suffix.lower()
        content_type = file.content_type or ""

        if ext not in ACCEPTED_EXTENSIONS and content_type not in ACCEPTED_TYPES:
            results.append({"filename": file.filename, "error": "Unsupported file type"})
            continue

        # Read file
        content = await file.read()
        if len(content) < 100:
            results.append({"filename": file.filename, "error": "File too small"})
            continue

        # Compute hash for dedup
        file_hash = hashlib.sha256(content).hexdigest()

        # Check for duplicate
        existing = [p for p in db["photos"]
                    if p.get("file_hash") == file_hash and p.get("user_id") == user["id"]]
        if existing:
            results.append({"filename": file.filename, "error": "Duplicate", "id": existing[0]["id"]})
            continue

        # Save file
        photo_id = db["next_photo_id"]
        # Determine extension (convert HEIC to JPG for storage)
        save_ext = ".jpg" if ext in (".heic", ".heif") else ext
        photo_filename = f"{photo_id}{save_ext}"
        photo_path = user_dir / photo_filename

        # If HEIC, convert before saving
        if ext in (".heic", ".heif"):
            try:
                from io import BytesIO
                heif_img = Image.open(BytesIO(content))
                heif_img = fix_exif_rotation(heif_img)
                if heif_img.mode not in ("RGB", "RGBA"):
                    heif_img = heif_img.convert("RGB")
                heif_img.save(photo_path, "JPEG", quality=92)
                heif_img.close()
            except Exception as e:
                logger.error(f"HEIC conversion failed: {e}")
                results.append({"filename": file.filename, "error": "HEIC conversion failed"})
                continue
        else:
            with open(photo_path, "wb") as f:
                f.write(content)

        # Extract EXIF
        exif_data = extract_exif(photo_path)

        # Get image dimensions
        try:
            img = Image.open(photo_path)
            width, height = img.size
            img.close()
        except Exception:
            width, height = 0, 0

        # Compute date taken
        file_mtime = photo_path.stat().st_mtime
        date_taken = compute_date_taken(exif_data, file_mtime)

        # Create photo record
        photo = {
            "id": photo_id,
            "user_id": user["id"],
            "filename": photo_filename,
            "original_filename": file.filename or photo_filename,
            "file_hash": file_hash,
            "file_size": len(content) if ext not in (".heic", ".heif") else photo_path.stat().st_size,
            "width": width,
            "height": height,
            "content_type": content_type or "image/jpeg",
            "date_taken": date_taken,
            "exif": exif_data,
            "albums": [album] if album else [],
            "favorite": False,
            "caption": "",
            "tags": [],
            "created_at": datetime.now().isoformat(),
        }
        db["photos"].append(photo)
        db["next_photo_id"] += 1

        # Generate thumbnails (non-blocking would be ideal, but simple for now)
        generate_thumbnails(photo_path, photo_id)

        results.append({
            "id": photo_id,
            "filename": photo_filename,
            "width": width,
            "height": height,
        })
        logger.info(f"User {user['username']} uploaded photo {photo_id}: {file.filename}")

    save_db(db)
    return {"results": results}


# ── Photo Browse ────────────────────────────────────────────────────────

@app.get("/api/photos")
def get_photos(
    album: str = "", year: str = "", month: str = "", favorite: str = "",
    q: str = "", sort: str = "date_taken", limit: int = 100, offset: int = 0,
    user: dict = Depends(get_current_user),
):
    db = load_db()
    photos = [p for p in db["photos"] if p.get("user_id") == user["id"]]

    if album:
        photos = [p for p in photos if album in p.get("albums", [])]
    if year:
        photos = [p for p in photos if p.get("date_taken", "").startswith(year)]
    if year and month:
        prefix = f"{year}-{month.zfill(2)}"
        photos = [p for p in photos if p.get("date_taken", "").startswith(prefix)]
    if favorite == "true":
        photos = [p for p in photos if p.get("favorite", False)]
    if q:
        q_lower = q.lower()
        photos = [p for p in photos if
                  q_lower in p.get("caption", "").lower() or
                  q_lower in " ".join(p.get("tags", [])).lower() or
                  q_lower in p.get("original_filename", "").lower()]

    # Sort
    if sort == "newest":
        photos.sort(key=lambda p: p.get("date_taken", ""), reverse=True)
    elif sort == "oldest":
        photos.sort(key=lambda p: p.get("date_taken", ""))
    else:
        photos.sort(key=lambda p: p.get("date_taken", ""), reverse=True)

    total = len(photos)
    photos = photos[offset:offset + limit]

    # Build response without heavy EXIF data
    result = []
    for p in photos:
        result.append({
            "id": p["id"],
            "filename": p["filename"],
            "original_filename": p.get("original_filename", ""),
            "width": p.get("width", 0),
            "height": p.get("height", 0),
            "file_size": p.get("file_size", 0),
            "date_taken": p.get("date_taken", ""),
            "albums": p.get("albums", []),
            "favorite": p.get("favorite", False),
            "caption": p.get("caption", ""),
            "tags": p.get("tags", []),
            "created_at": p.get("created_at", ""),
        })
    return {"photos": result, "total": total, "offset": offset, "limit": limit}


@app.get("/api/photos/{photo_id}")
def get_photo_detail(photo_id: int, user: dict = Depends(get_current_user)):
    db = load_db()
    for p in db["photos"]:
        if p["id"] == photo_id and p["user_id"] == user["id"]:
            # Strip heavy exif for light response
            result = {k: v for k, v in p.items() if k != "exif"}
            result["exif_summary"] = {}
            exif = p.get("exif", {})
            for key in ["Make", "Model", "LensModel", "FocalLength",
                        "ExposureTime", "FNumber", "ISO",
                        "latitude", "longitude"]:
                if key in exif:
                    result["exif_summary"][key] = exif[key]
            return result
    return {"error": "Photo not found"}


@app.get("/api/photos/{photo_id}/full")
def get_photo_full(photo_id: int, user: dict = Depends(get_current_user)):
    """Serve full-resolution photo."""
    db = load_db()
    for p in db["photos"]:
        if p["id"] == photo_id and p["user_id"] == user["id"]:
            photo_path = PHOTOS_DIR / str(p["user_id"]) / p["filename"]
            if photo_path.exists():
                content_type = "image/jpeg"
                if p["filename"].endswith(".png"):
                    content_type = "image/png"
                elif p["filename"].endswith(".webp"):
                    content_type = "image/webp"
                elif p["filename"].endswith(".gif"):
                    content_type = "image/gif"
                return FileResponse(photo_path, media_type=content_type)
    raise HTTPException(status_code=404, detail="Photo not found")


@app.get("/api/photos/{photo_id}/thumb/{size}")
def get_photo_thumb(photo_id: int, size: str, user: dict = Depends(get_current_user)):
    """Serve thumbnail (sm/md/lg)."""
    if size not in THUMB_SIZES:
        size = "md"
    thumb_path = THUMBS_DIR / size / f"{photo_id}.webp"
    if thumb_path.exists():
        return FileResponse(thumb_path, media_type="image/webp")
    # Fallback: generate on the fly
    db = load_db()
    for p in db["photos"]:
        if p["id"] == photo_id and p["user_id"] == user["id"]:
            photo_path = PHOTOS_DIR / str(p["user_id"]) / p["filename"]
            if photo_path.exists():
                generate_thumbnails(photo_path, photo_id)
                if thumb_path.exists():
                    return FileResponse(thumb_path, media_type="image/webp")
    raise HTTPException(status_code=404, detail="Thumbnail not found")


@app.patch("/api/photos/{photo_id}")
async def update_photo(photo_id: int, request: Request, user: dict = Depends(get_current_user)):
    body = await request.json()
    db = load_db()
    for p in db["photos"]:
        if p["id"] == photo_id and p["user_id"] == user["id"]:
            for key in ["caption", "tags", "favorite", "albums"]:
                if key in body:
                    p[key] = body[key]
            save_db(db)
            return {"status": "ok"}
    return {"error": "Photo not found"}


@app.delete("/api/photos/{photo_id}")
def delete_photo(photo_id: int, user: dict = Depends(get_current_user)):
    db = load_db()
    to_delete = None
    for p in db["photos"]:
        if p["id"] == photo_id and p["user_id"] == user["id"]:
            to_delete = p
            break
    if not to_delete:
        return {"error": "Photo not found"}

    # Delete file
    photo_path = PHOTOS_DIR / str(user["id"]) / to_delete["filename"]
    if photo_path.exists():
        photo_path.unlink()

    # Delete thumbnails
    for size in THUMB_SIZES:
        thumb = THUMBS_DIR / size / f"{photo_id}.webp"
        if thumb.exists():
            thumb.unlink()

    # Remove from albums
    for album in to_delete.get("albums", []):
        for a in db.get("albums", []):
            if a["name"] == album and user["id"] == a.get("user_id"):
                if photo_id in a.get("photo_ids", []):
                    a["photo_ids"].remove(photo_id)

    db["photos"] = [p for p in db["photos"] if not (p["id"] == photo_id and p["user_id"] == user["id"])]
    save_db(db)
    return {"status": "ok"}


# ── Albums ──────────────────────────────────────────────────────────────

@app.get("/api/albums")
def get_albums(user: dict = Depends(get_current_user)):
    db = load_db()
    albums = [a for a in db.get("albums", []) if a.get("user_id") == user["id"]]
    for a in albums:
        a["photo_count"] = len(a.get("photo_ids", []))
        # Cover photo
        if a.get("photo_ids"):
            a["cover_id"] = a["photo_ids"][-1]
        else:
            a["cover_id"] = None
    return albums


@app.post("/api/albums")
async def create_album(request: Request, user: dict = Depends(get_current_user)):
    body = await request.json()
    name = body.get("name", "").strip()
    if not name:
        return {"error": "Name is required"}
    db = load_db()
    for a in db.get("albums", []):
        if a["name"] == name and a.get("user_id") == user["id"]:
            return {"error": "Album already exists"}
    album = {
        "id": db["next_album_id"],
        "user_id": user["id"],
        "name": name,
        "description": body.get("description", ""),
        "cover_id": None,
        "photo_ids": [],
        "created_at": datetime.now().isoformat(),
    }
    db.setdefault("albums", []).append(album)
    db["next_album_id"] += 1
    save_db(db)
    return album


@app.patch("/api/albums/{album_id}")
async def update_album(album_id: int, request: Request, user: dict = Depends(get_current_user)):
    body = await request.json()
    db = load_db()
    for a in db.get("albums", []):
        if a["id"] == album_id and a.get("user_id") == user["id"]:
            if "name" in body:
                a["name"] = body["name"]
            if "description" in body:
                a["description"] = body["description"]
            if "photo_ids" in body:
                a["photo_ids"] = body["photo_ids"]
            save_db(db)
            return {"status": "ok"}
    return {"error": "Album not found"}


@app.delete("/api/albums/{album_id}")
def delete_album(album_id: int, user: dict = Depends(get_current_user)):
    db = load_db()
    db["albums"] = [a for a in db.get("albums", [])
                    if not (a["id"] == album_id and a.get("user_id") == user["id"])]
    # Remove album from photos
    for p in db["photos"]:
        if p["user_id"] == user["id"]:
            p["albums"] = [a for a in p.get("albums", []) if a != album_id]
    save_db(db)
    return {"status": "ok"}


@app.post("/api/albums/{album_id}/photos/{photo_id}")
def add_photo_to_album(album_id: int, photo_id: int, user: dict = Depends(get_current_user)):
    db = load_db()
    for a in db.get("albums", []):
        if a["id"] == album_id and a.get("user_id") == user["id"]:
            if photo_id not in a.get("photo_ids", []):
                a.setdefault("photo_ids", []).append(photo_id)
            save_db(db)
            # Also add album to photo record
            for p in db["photos"]:
                if p["id"] == photo_id and p["user_id"] == user["id"]:
                    if a["name"] not in p.get("albums", []):
                        p.setdefault("albums", []).append(a["name"])
            save_db(db)
            return {"status": "ok"}
    return {"error": "Album not found"}


@app.delete("/api/albums/{album_id}/photos/{photo_id}")
def remove_photo_from_album(album_id: int, photo_id: int, user: dict = Depends(get_current_user)):
    db = load_db()
    for a in db.get("albums", []):
        if a["id"] == album_id and a.get("user_id") == user["id"]:
            if photo_id in a.get("photo_ids", []):
                a["photo_ids"].remove(photo_id)
            for p in db["photos"]:
                if p["id"] == photo_id and p["user_id"] == user["id"]:
                    if a["name"] in p.get("albums", []):
                        p["albums"].remove(a["name"])
            save_db(db)
            return {"status": "ok"}
    return {"error": "Album not found"}


# ── Timeline / Stats ───────────────────────────────────────────────────

@app.get("/api/timeline")
def get_timeline(user: dict = Depends(get_current_user)):
    """Get year/month counts for timeline navigation."""
    db = load_db()
    photos = [p for p in db["photos"] if p["user_id"] == user["id"]]
    timeline = {}
    for p in photos:
        dt = p.get("date_taken", p.get("created_at", ""))[:7]  # YYYY-MM
        if dt:
            year = dt[:4]
            month = dt[5:7]
            if year not in timeline:
                timeline[year] = {}
            timeline[year][month] = timeline[year].get(month, 0) + 1
    return timeline


@app.get("/api/stats")
def get_stats(user: dict = Depends(get_current_user)):
    db = load_db()
    photos = [p for p in db["photos"] if p["user_id"] == user["id"]]
    total_size = sum(p.get("file_size", 0) for p in photos)
    return {
        "total_photos": len(photos),
        "total_size_mb": round(total_size / 1048576, 1),
        "total_size_gb": round(total_size / 1073741824, 2),
        "albums": len([a for a in db.get("albums", []) if a.get("user_id") == user["id"]]),
        "favorites": len([p for p in photos if p.get("favorite")]),
    }


app.mount("/", StaticFiles(directory=str(_BASE / "static"), html=True), name="static")