# Installing Kharcha as an Android App (PWA) & Building an Android APK

Your **Personal Kharcha & UPI Budget Tracker** is configured as an installable Progressive Web App (`static/manifest.json` + `static/sw.js` + `192x192` / `512x512` PNG icons) with real-time sync to the central SQLite database (`kharcha.db`) and Admin Panel (`/admin`).

---

## Option A — Test & Install Immediately Over Local Wi-Fi (PWA)

1. Run the Flask server on your computer (already bound to `0.0.0.0`):
   ```bash
   python app.py
   ```
2. Find your computer's local IP address:
   - Windows: run `ipconfig` and copy your **IPv4 Address** (e.g., `192.168.1.42`).
3. On your Android phone (connected to the same Wi-Fi), open Chrome and visit:
   - `http://<YOUR-COMPUTER-IP>:5000`
4. Tap **Profile → Install App on Phone** (or Chrome's **⋮ → Add to Home screen / Install app**).
   - *Note:* Chrome shows the native one-tap **Install App** prompt automatically over `https://` or `http://localhost`; on plain `http://192.168.x.x` LAN URLs, use Chrome's **⋮ → Add to Home screen** or deploy to HTTPS using Option B below.

---

## Option B — Host Online in 2 Minutes (Free HTTPS URL)

### Deploy on Render.com
1. Push this project folder to a GitHub repository.
2. Go to [https://render.com](https://render.com) → **New +** → **Web Service** and connect your repository.
3. Render automatically detects `requirements.txt` (`flask`, `gunicorn`), `Procfile`, and `render.yaml`:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn app:app --workers 2 --threads 4 --bind 0.0.0.0:$PORT`
4. (Optional for persistent SQLite storage across redeploys): attach a Render Disk mounted at `/data` and set environment variable `KHARCHA_DB_PATH=/data/kharcha.db`.
5. Once deployed, Render gives you a live HTTPS URL such as `https://kharcha-budget-tracker.onrender.com`.
   - Open `https://<your-app>.onrender.com` on Android Chrome → the native **"Install App"** banner and **Install App on Phone** button will install Kharcha in full-screen `standalone` mode.
   - Open `https://<your-app>.onrender.com/admin` on desktop (`admin` / `1234`) to view real-time synced mobile transactions.

### Deploy on PythonAnywhere
1. Upload the project files to PythonAnywhere (e.g. `/home/<username>/kharcha`).
2. Create a virtualenv and run `pip install -r requirements.txt`.
3. Add a **Manual Web App** (Python 3.12), point the WSGI file to import `app` from `app.py`, and reload.
4. Visit `https://<username>.pythonanywhere.com`.

---

## Option C — Package Into a Real `.apk` File Using PWABuilder

Once your app is live on an **HTTPS** URL (from Render.com or PythonAnywhere):

1. Open [https://www.pwabuilder.com](https://www.pwabuilder.com).
2. Paste your live HTTPS URL (e.g. `https://kharcha-budget-tracker.onrender.com`) and click **Start**.
3. PWABuilder will validate:
   - `manifest.json` (`name`, `short_name`, `display: standalone`, `#0F172A`, `#10B981`, `192x192` & `512x512` PNG icons)
   - Service Worker (`/static/sw.js` with `Service-Worker-Allowed: /`)
4. Click **Package for Stores** → choose **Android** → **Generate Package**.
5. Download the generated `.zip` archive, extract it, and copy the signed `.apk` file onto your Android phone.
6. Tap the `.apk` file on your Android phone (allow *Install unknown apps* if prompted) to install Kharcha as a native Android APK.
7. Every entry added, edited, or deleted inside the Android APK syncs immediately to the central `kharcha.db` and appears live in `/admin`.
