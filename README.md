# 📸 PhotoVault

**Self-hosted photo storage — your photos, your server, your rules.**

A lightweight, privacy-first photo management app you can run on any Windows PC. Upload from your phone's browser, organize with albums, browse on a timeline — all without sending your photos to anyone else's cloud.

## Features

- **🖼️ Gallery** — Responsive grid with thumbnails (small/medium/large)
- **📱 Mobile-friendly** — Upload from camera roll, swipe through photos in lightbox
- **🍎 iPhone support** — HEIC/HEIF auto-converted to JPEG on upload
- **🔍 EXIF preservation** — Camera model, GPS coordinates, auto-rotation fix
- **📁 Albums** — Create, add/remove photos, cover images
- **⭐ Favorites** — Star photos for quick access
- **📅 Timeline** — Browse photos by year and month
- **🔎 Deduplication** — SHA-256 hash check prevents duplicate uploads
- **👤 User accounts** — Multi-user with per-user photo isolation
- **🛡️ Admin panel** — User management, storage stats, promote/demote roles
- **🔒 JWT authentication** — Secure token-based auth with 72-hour expiry
- **🏷️ Auto-tagging** — *(coming soon)* AI-powered photo tagging

## Quick Start

### Prerequisites

- **Python 3.11+** (3.12+ recommended)
- **pip** (comes with Python)
- **Windows** (Linux/macOS works with minor path adjustments)

### 1. Download & Extract

Download `PhotoVault.zip` and extract to any folder, e.g. `C:\PhotoVault`.

### 2. Create Virtual Environment

```cmd
cd C:\PhotoVault
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Run

```cmd
PhotoVault.bat
```

Or manually:

```cmd
set DATA_DIR=C:\PhotoVault\data
set PHOTOS_DIR=C:\PhotoVault\photos
set THUMBS_DIR=C:\PhotoVault\thumbnails
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 9190
```

### 4. Open in Browser

Go to **http://localhost:9190**

The first time you visit, you'll see the **First Run Setup** wizard. Create your admin account — this first user gets full control over the server. After that, other users can register and will get standard (non-admin) accounts.

## Configuration

PhotoVault uses environment variables for all paths, so you can customize where data lives:

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `./data` | Database, JWT secret, metadata |
| `PHOTOS_DIR` | `./photos` | Full-resolution uploaded photos |
| `THUMBS_DIR` | `./thumbnails` | Auto-generated WebP thumbnails |

The `.bat` file sets these for you. Edit it to match your setup.

### Directory Structure

```
PhotoVault/
├── main.py              # FastAPI backend (all API logic)
├── requirements.txt     # Python dependencies
├── PhotoVault.bat       # Windows launcher script
├── README.md            # This file
├── static/
│   └── index.html       # Frontend SPA (gallery, upload, albums, admin)
├── data/                # Created at runtime
│   ├── photovault.db    # JSON database (users, photos, albums)
│   └── .jwt_secret      # Auto-generated JWT signing key
├── photos/              # Created at runtime
│   └── {user_id}/       # Per-user photo storage
│       └── {id}.jpg     # Original photos (or .png/.webp)
└── thumbnails/          # Created at runtime
    ├── sm/              # 300px WebP thumbnails
    ├── md/              # 800px WebP thumbnails
    └── lg/              # 1920px WebP thumbnails
```

## API Reference

All endpoints require JWT authentication (except `/api/auth/*` and `/api/status`).

### Authentication

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/auth/register` | Create account (first user = admin) |
| POST | `/api/auth/login` | Login, returns JWT token |
| GET | `/api/auth/me` | Get current user profile |
| PATCH | `/api/auth/profile` | Update display name/email |
| POST | `/api/auth/change-password` | Change password |

### Photos

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/photos/upload` | Upload photo(s) — multipart form |
| GET | `/api/photos` | List photos (params: `limit`, `year`, `month`, `album`, `favorite`) |
| GET | `/api/photos/{id}` | Get photo metadata |
| GET | `/api/photos/{id}/full` | Download full-resolution photo |
| GET | `/api/photos/{id}/thumb/{size}` | Get thumbnail (`sm`, `md`, `lg`) |
| PATCH | `/api/photos/{id}` | Update photo (favorite, etc.) |
| DELETE | `/api/photos/{id}` | Delete photo and thumbnails |

### Albums

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/albums` | List user's albums |
| POST | `/api/albums` | Create album (`{name}`) |
| GET | `/api/albums/{id}` | Get album details with photos |
| PATCH | `/api/albums/{id}` | Update album name |
| DELETE | `/api/albums/{id}` | Delete album |
| POST | `/api/albums/{id}/photos/{photo_id}` | Add photo to album |
| DELETE | `/api/albums/{id}/photos/{photo_id}` | Remove photo from album |

### Other

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/timeline` | Year/month photo counts |
| GET | `/api/stats` | Storage stats (photo count, MB/GB, albums, favorites) |
| GET | `/api/status` | Server status (no auth required) |

### Admin Only

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/admin/users` | List all users with stats |
| PATCH | `/api/admin/users/{id}` | Promote/demote user role |
| DELETE | `/api/admin/users/{id}` | Delete user and all their photos |
| POST | `/api/admin/users/{id}/reset-password` | Reset a user's password |

## Reverse Proxy (Optional)

To access PhotoVault from other devices on your network or over the internet, put it behind a reverse proxy like **nginx** or **Caddy**.

### nginx Example

```nginx
location /photovault/ {
    proxy_pass http://127.0.0.1:9190/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 100M;  # Allow large photo uploads
    proxy_read_timeout 600s;
}
```

### Caddy Example

```
photovault.yourdomain.com {
    reverse_proxy localhost:9190
}
```

### Access from Mobile

Once behind a reverse proxy with HTTPS:
1. Open the URL on your phone's browser
2. Tap the Upload tab
3. Select photos from your camera roll
4. They upload directly to your server

You can also add the page to your home screen for app-like access.

## Auto-Start on Boot (Windows)

Create a Task Scheduler task to run PhotoVault automatically:

```cmd
schtasks /create /tn "PhotoVault" /tr "C:\PhotoVault\PhotoVault.bat" /sc onlogon /rl limited
```

Or use Task Scheduler GUI:
1. Action → Create Basic Task
2. Name: `PhotoVault`
3. Trigger: `When I log on`
4. Action: `Start a program`
5. Program: `C:\PhotoVault\PhotoVault.bat`

## Security Notes

- **JWT tokens** expire after 72 hours — users must re-login
- **Per-user isolation** — users can only see and manage their own photos
- **Admin privileges** — only admins can manage users or access the admin panel
- **First user = admin** — the very first account created becomes admin automatically
- **No external services** — PhotoVault makes zero outbound connections (no telemetry, no cloud)
- **Data stays local** — all photos and metadata live on your machine

## Supported Formats

| Format | Extension | Notes |
|--------|-----------|-------|
| JPEG | `.jpg`, `.jpeg` | Most common |
| PNG | `.png` | Lossless |
| WebP | `.webp` | Modern, small |
| GIF | `.gif` | Animated supported |
| HEIC/HEIF | `.heic`, `.heif` | iPhone default — auto-converted to JPEG |
| TIFF | `.tiff`, `.tif` | High quality |
| BMP | `.bmp` | Uncompressed |
| AVIF | `.avif` | Next-gen |

## Troubleshooting

**"No module named 'pillow_heif'"** — HEIC support needs `pillow-heif`. If you don't need iPhone photo support, you can remove the `register_heif_opener()` line from `main.py` and the `pillow-heif` line from `requirements.txt`.

**Upload fails with 413 error** — Your reverse proxy may have a small `client_max_body_size`. Increase it (e.g. `100M` for nginx).

**Photos not showing** — Check that `PHOTOS_DIR` and `THUMBS_DIR` are correct and the app has write access.

**Port 9190 already in use** — Edit `PhotoVault.bat` and change `--port 9190` to another port.

## License

MIT — use it, share it, modify it. Just keep the license notice.

## Credits

Built with:
- [FastAPI](https://fastapi.tiangolo.com/) — Python web framework
- [Pillow](https://python-pillow.org/) — Image processing
- [pillow-heif](https://github.com/bigcat88/pillow_heif) — HEIC/HEIF support
- [python-jose](https://github.com/mpdavis/python-jose) — JWT tokens
- [bcrypt](https://github.com/pyca/bcrypt) — Password hashing
- [uvicorn](https://uvicorn.org/) — ASGI server