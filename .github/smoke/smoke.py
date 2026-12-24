"""Uses the running containers the way a deployment is used. Standard library only."""
import json
import subprocess
import time
import urllib.error
import urllib.request

API = "http://localhost:8000"
token = None


def call(method, path, body=None):
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    request = urllib.request.Request(API + path, json.dumps(body).encode() if body is not None else None, headers, method=method)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read() or "null")


def compose(*args):
    return subprocess.run(["docker", "compose", *args], check=True, capture_output=True, text=True).stdout.strip()


def until(what, test, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if value := test():
                print("ok:", what, flush=True)
                return value
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(1)
    raise SystemExit(f"FAILED: {what}")


def worker_python(code):
    return compose("exec", "-T", "worker", "python", "-c", code)


def collect(project):
    run = call("POST", f"/projects/{project}/scrape")["id"]
    return until("the worker finished a collection", lambda: (
        lambda r: r if r["status"] not in ("QUEUED", "RUNNING", "RETRYING") else None)(call("GET", f"/scrape-runs/{run}")))


until("the API reaches the database and Redis", lambda: call("GET", "/ready"))
assert "(head)" in compose("exec", "-T", "api", "alembic", "current"), "not migrated"
until("the worker started", lambda: "Starting worker for" in compose("logs", "worker"))

person = {"email": "smoke@example.com", "password": "local-Test-pass-1", "full_name": "Smoke"}
call("POST", "/auth/register", person)
token = call("POST", "/auth/login", person)["access_token"]
project = call("POST", "/projects", {"name": "Smoke"})["id"]
added = call("POST", f"/projects/{project}/competitors/direct",
             {"business_name": "Cafe", "source_url": "https://maps.google.com/?cid=1"})
print("run:", collect(project)["status"])

browser = worker_python('''
import asyncio
from app.scraper.google_maps.browser import BrowserManager
async def main():
    manager = BrowserManager()
    page = await manager.new_page()
    await page.set_content("<main>" + "<p>post</p>" * 20000 + "</main>")
    print(await page.locator("p").count())
    await manager.stop()
asyncio.run(main())
''')
assert browser.endswith("20000"), browser
peak = compose("exec", "-T", "worker", "sh", "-c", "cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0")
print(f"ok: Chromium runs in the worker, highest memory use {int(peak) // 2**20} MB of 512 MB")

compose("restart", "redis")
until("the API is ready after Redis restarted", lambda: call("GET", "/ready"))
print("run after the restart:", collect(project)["status"])
compose("restart", "api")
until("the API is ready after a restart on the migrated database", lambda: call("GET", "/ready"))
assert "Traceback" not in compose("logs", "api"), "the API logged an error"
