"""Exercise the real Studio on an isolated CI runner using its installed ChromeDriver."""

import base64
import subprocess
import tempfile
import time
from pathlib import Path

import httpx


def wait_for(check, description, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except httpx.ConnectError:
            pass
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for {description}")


def smoke(client):
    def execute(script):
        return client.post("execute/sync", json={"script": script, "args": []}).raise_for_status().json()["value"]

    def click(label):
        execute(f"""
          const buttons = [...document.querySelectorAll('button')];
          const target = buttons.find(b => b.textContent.trim() === '{label}' ||
            b.getAttribute('aria-label') === '{label}');
          if (!target || target.disabled) throw Error('Missing button {label}');
          target.click();
        """)

    def visible(selector):
        return execute(f"return !!document.querySelector('{selector}')?.getClientRects().length")

    client.post("url", json={"url": "http://127.0.0.1:5173"}).raise_for_status()
    wait_for(lambda: visible(".screen .subtitle"), "playable sample and captions", 120)
    for width, height in [(1440, 1000), (390, 844)]:
        client.post("goog/cdp/execute", json={
            "cmd": "Emulation.setDeviceMetricsOverride",
            "params": {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 600},
        }).raise_for_status()
        wait_for(lambda: execute(f"return innerWidth === {width}"), "viewport")
        metrics = execute("""
            const screen = document.querySelector('.screen').getBoundingClientRect();
            return [document.documentElement.scrollWidth, innerWidth, screen.width, screen.height];
        """)
        page, viewport, w, h = metrics
        print("Layout dimensions", metrics, flush=True)
        assert page <= viewport and w >= 140 and abs(w / h - 9 / 16) < 0.01, metrics
        assert visible(".timeline") and visible(".cue textarea")
        png = client.get("screenshot").raise_for_status().json()["value"]
        Path(f"editor-{width}.png").write_bytes(base64.b64decode(png, validate=True))

    click("New project")
    assert visible("dialog #video-url")
    click("Local file")
    assert visible('dialog input[type="file"]')
    assert execute("return document.querySelectorAll('.processor button')[1].disabled")
    assert visible('dialog select') and execute("return !!document.querySelector('dialog option[value=speaker]')")
    click("Video URL")
    assert visible("dialog #video-url")
    click("Close")
    click("Style")
    click("gold")
    wait_for(lambda: execute("return document.querySelector('.subtitle').style.color === 'rgb(255, 218, 96)'"),
             "gold captions")
    click("pop")
    assert execute("return document.querySelector('.subtitle').style.transform.startsWith('scale(')")
    click("Trim")
    assert visible(".field-row input")
    click("Find and remove pauses")
    wait_for(lambda: visible('.pause-tool [role="status"]'), "silent clip left untouched")
    click("Captions")
    click("Delete caption 3")
    wait_for(lambda: execute("return document.querySelectorAll('.cue').length === 2"), "caption removal")
    click("Undo")
    wait_for(lambda: execute("return document.querySelectorAll('.cue').length === 3"), "undo")
    click("Tracks")

    def type_input(label, text):
        ref = client.post("element", json={
            "using": "css selector", "value": f'input[aria-label="{label}"]',
        }).raise_for_status().json()["value"]
        element = ref["element-6066-11e4-a52e-4f735466cecf"]
        client.post(f"element/{element}/value", json={"text": text}).raise_for_status()

    type_input("Preset name", "Interview")
    click("Save preset")
    wait_for(lambda: visible(".preset-row"), "saved preset")
    click("Style")
    click("white")
    click("Tracks")
    click("Apply preset Interview")
    wait_for(lambda: execute("return document.querySelector('.subtitle').style.color === 'rgb(255, 218, 96)'"),
             "preset restored caption color")
    with tempfile.TemporaryDirectory() as temp:
        for kind, label, filename, spec in [
            ("video", "Choose B-roll", "insert.mp4", "color=blue:s=180x320:r=24:d=1.5"),
            ("music", "Choose music", "tone.wav", "sine=f=440:d=3"),
        ]:
            source = Path(temp).resolve() / filename
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", spec, str(source)], check=True)
            type_input(label, str(source))
            wait_for(lambda: visible(".track-item." + kind), kind + " track added", 120)
    assert execute("return document.documentElement.scrollWidth <= innerWidth")
    wait_for(lambda: execute("""
      const previews = document.querySelectorAll('.media-preview');
      return previews.length === 2 && [...previews].every(el => el.readyState >= 2);
    """), "playable B-roll and music tracks")
    click("Remove item")
    wait_for(lambda: not visible(".track-item.music"), "removed music")
    click("Undo")
    wait_for(lambda: visible(".track-item.music"), "restored music")
    print("Verified track import, placement, browser presets, removal and undo", flush=True)
    click("Export")
    click("Render and save copy")
    wait_for(lambda: execute("return document.querySelector('dialog video')?.readyState >= 2"),
             "rendered sample playback", 150)
    assert execute("return document.querySelector('dialog a[download]').href.includes('/files/studio-samples/edit_')")
    print("Verified editor, undo, rendering and saved MP4 playback", flush=True)


if __name__ == "__main__":
    driver = subprocess.Popen(["chromedriver", "--port=9515"])
    try:
        with httpx.Client(base_url="http://127.0.0.1:9515", trust_env=False, timeout=45) as remote:
            wait_for(lambda: remote.get("/status").is_success, "ChromeDriver", 15)
            response = remote.post("/session", json={"capabilities": {"alwaysMatch": {
                "browserName": "chrome", "goog:chromeOptions": {"args": ["--headless", "--disable-gpu"]},
            }}})
            if response.is_error:
                raise RuntimeError(response.text[:500])
            session = "/session/" + response.json()["value"]["sessionId"] + "/"
            try:
                with httpx.Client(base_url=str(remote.base_url.join(session)), trust_env=False, timeout=60) as browser:
                    smoke(browser)
            finally:
                remote.delete(session.rstrip("/"))
    finally:
        driver.terminate()
        driver.wait(timeout=15)
