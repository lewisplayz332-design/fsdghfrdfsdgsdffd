# language: Python, file: app.py, runtime: Python 3.10+
import os
import sys
import uuid
import subprocess
import threading
import time
import importlib.util
import requests
from flask import Flask, request, jsonify, render_template_string, redirect, url_for

app = Flask(__name__)
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

FILES = {}
LOGS = {}
PROCESSES = {}
STDIN_PIPES = {}

def load_html():
    try:
        with open("index.html", "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1>index.html missing</h1>"

def log_to_file(file_id, msg):
    if file_id not in LOGS:
        LOGS[file_id] = []
    timestamp = time.strftime("%H:%M:%S")
    LOGS[file_id].append(f"[{timestamp}] {msg}")
    if len(LOGS[file_id]) > 1000:
        LOGS[file_id].pop(0)

def keep_alive():
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url: return
    while True:
        time.sleep(300)
        try: requests.get(url, timeout=15)
        except: pass

if not any(t.name == "KeepAlive" for t in threading.enumerate()):
    threading.Thread(target=keep_alive, name="KeepAlive", daemon=True).start()

def auto_install(file_id, filepath):
    log_to_file(file_id, "🔍 Scanning imports...")
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            code = f.read()
    except Exception as e:
        log_to_file(file_id, f"❌ Can't read file: {e}")
        return

    imports = set()
    for line in code.splitlines():
        line = line.strip()
        if line.startswith("import "):
            imports.add(line.split()[1].split(".")[0].split(",")[0])
        elif line.startswith("from ") and " import " in line:
            imports.add(line.split()[1].split(".")[0])

    pip_map = {
        "telegram": "python-telegram-bot", "telethon": "telethon",
        "pyrogram": "pyrogram", "discord": "discord.py",
        "nextcord": "nextcord", "pycord": "py-cord",
        "hikari": "hikari", "aiogram": "aiogram",
        "dotenv": "python-dotenv", "PIL": "Pillow",
    }
    stdlib = set(sys.builtin_module_names) | {
        "os", "sys", "time", "json", "random", "re", "math", "subprocess",
        "threading", "asyncio", "uuid", "datetime", "hashlib", "base64",
        "inspect", "shutil", "socket", "traceback", "logging", "typing",
        "collections", "itertools", "functools", "io", "pathlib", "urllib",
    }

    missing = []
    for mod in imports:
        if mod in stdlib: continue
        try:
            if importlib.util.find_spec(mod) is None:
                missing.append(pip_map.get(mod, mod))
        except Exception: pass

    if not missing:
        log_to_file(file_id, "✅ Dependencies ready.")
        return

    log_to_file(file_id, f"📦 Installing: {', '.join(missing)}")
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet"] + missing)
        log_to_file(file_id, "✅ pip install complete.")
    except Exception as e:
        log_to_file(file_id, f"❌ pip failed: {e}")

def run_file_process(file_id, filepath):
    log_to_file(file_id, f"🚀 Launching {FILES[file_id]['original_name']}")
    auto_install(file_id, filepath)

    # FIX: Use basename to avoid 'uploads/uploads/...' path issues.
    script_name = os.path.basename(filepath)
    
    try:
        process = subprocess.Popen(
            [sys.executable, "-u", script_name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=app.config['UPLOAD_FOLDER'], # Run inside 'uploads/'
            bufsize=1,
        )
        PROCESSES[file_id] = process
        STDIN_PIPES[file_id] = process.stdin
        log_to_file(file_id, f"✅ Process started (PID {process.pid})")

        for line in iter(process.stdout.readline, ''):
            log_to_file(file_id, line.rstrip())
            if process.poll() is not None: break

        process.wait()
        log_to_file(file_id, f"🛑 Exited with code {process.returncode}")
    except Exception as e:
        log_to_file(file_id, f"❌ Execution error: {e}")
    finally:
        if file_id in PROCESSES: del PROCESSES[file_id]
        if file_id in STDIN_PIPES:
            try: STDIN_PIPES[file_id].close()
            except: pass
            del STDIN_PIPES[file_id]

@app.route('/')
def index():
    file_list = []
    for fid, meta in FILES.items():
        file_list.append({
            "id": fid, "name": meta["original_name"],
            "size": meta["size"], "running": fid in PROCESSES,
        })
    return render_template_string(load_html(), files=file_list)

@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files: return "No file part", 400
    file = request.files['file']
    if file.filename == '': return "No selected file", 400
    if not file.filename.endswith('.py'): return "Only .py files allowed", 400

    file_id = str(uuid.uuid4())
    save_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{file_id}.py")
    file.save(save_path)
    FILES[file_id] = {
        "original_name": file.filename,
        "size": os.path.getsize(save_path),
        "path": save_path,
    }
    LOGS[file_id] = []
    return redirect(url_for('index'))

@app.route('/run/<file_id>')
def run_file(file_id):
    if file_id not in FILES: return "Not found", 404
    if file_id in PROCESSES: return "Already running", 400
    threading.Thread(target=run_file_process, args=(file_id, FILES[file_id]["path"]), daemon=True).start()
    return redirect(url_for('index'))

@app.route('/stop/<file_id>')
def stop_file(file_id):
    if file_id in PROCESSES:
        try: PROCESSES[file_id].terminate()
        except: pass
        log_to_file(file_id, "⛔ Stopped manually.")
    return redirect(url_for('index'))

@app.route('/delete/<file_id>')
def delete_file(file_id):
    if file_id in PROCESSES:
        try: PROCESSES[file_id].terminate()
        except: pass
        del PROCESSES[file_id]
    if file_id in STDIN_PIPES:
        try: STDIN_PIPES[file_id].close()
        except: pass
        del STDIN_PIPES[file_id]
    if file_id in FILES:
        try: os.remove(FILES[file_id]["path"])
        except: pass
        del FILES[file_id]
    if file_id in LOGS: del LOGS[file_id]
    return redirect(url_for('index'))

@app.route('/logs/<file_id>')
def get_logs(file_id):
    return jsonify({"logs": LOGS.get(file_id, []), "running": file_id in PROCESSES})

@app.route('/stdin/<file_id>', methods=['POST'])
def send_stdin(file_id):
    if file_id not in PROCESSES:
        return jsonify({"error": "Process not running"}), 400
    pipe = STDIN_PIPES.get(file_id)
    if pipe is None:
        return jsonify({"error": "stdin not available"}), 400
    data = request.json or {}
    text = data.get("text", "")
    try:
        pipe.write(text + "\n")
        pipe.flush()
        log_to_file(file_id, f"⌨️  > {text}")
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
