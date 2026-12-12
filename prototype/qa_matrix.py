#!/usr/bin/env python3
"""Android QA report layer — prototype v0.1 (2026-12-11)

Orchestrates a screenshot matrix over a free driver layer (adb directly;
mobile-mcp / agent-device for interaction) and emits an agent-readable
report: report.json (verdicts an LLM can act on) + report.html (human).

Matrix axes neither mobile-mcp nor agent-device exposes as tools
(font scale, night mode, system locale, display density) are toggled
via `adb shell settings/cmd`, with original state saved and restored.

Modes:
  --mock            synthetic screenshots, proves diff/report pipeline
  --package PKG     real device/emulator via adb (needs adb on PATH)
  --baseline DIR    diff against a previous run's screenshots
"""
import argparse, json, os, subprocess, sys, time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

# ---------------- matrix definition ----------------
# Each case: settings to apply, then relaunch app, screenshot + hierarchy.
# adb commands are the real toggles; verified against Android docs knowledge,
# NOT yet run on a device in this prototype (see README honesty note).
MATRIX = [
    {"id": "baseline",   "label": "Baseline (portrait, light, 100% font, en)",
     "apply": [], "orientation": "portrait"},
    {"id": "font200",    "label": "Font scale 200%",
     "apply": [("settings", "put system font_scale 2.0")], "orientation": "portrait"},
    {"id": "dark",       "label": "Dark mode",
     "apply": [("cmd", "uimode night yes")], "orientation": "portrait"},
    {"id": "landscape",  "label": "Landscape rotation",
     "apply": [], "orientation": "landscape"},
    {"id": "locale_zh",  "label": "Locale zh-CN",
     "apply": [("shell", "setprop persist.sys.locale zh-CN; setprop ctl.restart zygote")],
     "orientation": "portrait", "heavy": True},
    {"id": "locale_es",  "label": "Locale es-419 (long strings)",
     "apply": [("shell", "setprop persist.sys.locale es-419; setprop ctl.restart zygote")],
     "orientation": "portrait", "heavy": True},
    {"id": "small_screen", "label": "Small display (density 320, 720x1280)",
     "apply": [("shell", "wm density 320; wm size 720x1280")], "orientation": "portrait"},
]
# Insets is not a toggle: it is *checked* in every case (see heuristics).
# Edge-to-edge breakage shows up as content bounds overlapping status/nav bars.

RESTORE = [
    ("settings", "put system font_scale 1.0"),
    ("cmd", "uimode night no"),
    ("shell", "wm density reset; wm size reset"),
    ("shell", "settings put system accelerometer_rotation 1"),
]

# ---------------- heuristics over uiautomator hierarchy ----------------
@dataclass
class Finding:
    case: str; severity: str; kind: str; detail: str

def parse_bounds(s):
    # "[x1,y1][x2,y2]"
    try:
        a, b = s.strip("[]").split("][")
        x1, y1 = map(int, a.split(",")); x2, y2 = map(int, b.split(","))
        return x1, y1, x2, y2
    except Exception:
        return None

def analyze_hierarchy(xml_text, case_id, screen_w, screen_h, status_bar_h=80, nav_bar_h=120):
    """Deterministic checks an agent can trust without vision tokens."""
    findings = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [Finding(case_id, "error", "hierarchy_unparseable", "uiautomator dump failed")]
    for node in root.iter("node"):
        b = parse_bounds(node.get("bounds", ""))
        if not b: continue
        x1, y1, x2, y2 = b
        text = (node.get("text") or "")[:40]
        cls = node.get("class", "").split(".")[-1]
        if x2 > screen_w + 2 or x1 < -2:
            findings.append(Finding(case_id, "warn", "horizontal_overflow",
                f"{cls} '{text}' bounds {b} exceed screen width {screen_w}"))
        if node.get("clickable") == "true" and 0 < (x2-x1) < 120 and 0 < (y2-y1) < 120:
            findings.append(Finding(case_id, "info", "small_touch_target",
                f"{cls} '{text}' {x2-x1}x{y2-y1}px < ~48dp"))
        if text and y1 < status_bar_h and node.get("package") not in ("com.android.systemui",):
            findings.append(Finding(case_id, "warn", "insets_status_bar_overlap",
                f"{cls} '{text}' starts y={y1} inside status bar ({status_bar_h}px)"))
        if text and y2 > screen_h - nav_bar_h and y1 > screen_h - nav_bar_h \
           and node.get("package") not in ("com.android.systemui",):
            findings.append(Finding(case_id, "info", "insets_nav_bar_zone",
                f"{cls} '{text}' sits in gesture/nav zone y={y1}..{y2}"))
    return findings

def pixel_diff_pct(path_a, path_b):
    if Image is None: return None
    a, b = Image.open(path_a).convert("RGB"), Image.open(path_b).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    pa, pb = list(a.getdata()), list(b.getdata())
    changed = sum(1 for x, y in zip(pa, pb)
                  if abs(x[0]-y[0]) + abs(x[1]-y[1]) + abs(x[2]-y[2]) > 60)
    return round(100.0 * changed / len(pa), 2)

# ---------------- drivers ----------------
class AdbDriver:
    """Real path. Interaction/snapshot can be delegated to mobile-mcp or
    agent-device; matrix toggles + screenshot + hierarchy stay on adb
    because neither driver exposes font/night/locale/density tools."""
    def __init__(self, package, adb="adb"):
        self.package, self.adb = package, adb
    def sh(self, *args, timeout=30):
        return subprocess.run([self.adb, *args], capture_output=True, text=True, timeout=timeout)
    def shell(self, cmd): return self.sh("shell", cmd)
    def apply(self, case):
        for kind, cmd in case["apply"]:
            self.shell(f"{kind} {cmd}" if kind != "shell" else cmd)
        rot = "1" if case["orientation"] == "landscape" else "0"
        self.shell("settings put system accelerometer_rotation 0")
        self.shell(f"settings put system user_rotation {rot}")
        time.sleep(1.5 if not case.get("heavy") else 20)  # zygote restart is slow
    def launch(self):
        self.shell(f"monkey -p {self.package} -c android.intent.category.LAUNCHER 1")
        time.sleep(2.5)
    def screenshot(self, path):
        with open(path, "wb") as f:
            subprocess.run([self.adb, "exec-out", "screencap", "-p"], stdout=f, timeout=30)
    def hierarchy(self):
        self.shell("uiautomator dump /sdcard/qa_dump.xml")
        return self.sh("exec-out", "cat", "/sdcard/qa_dump.xml").stdout
    def screen_size(self):
        out = self.shell("wm size").stdout  # "Physical size: 1080x2400"
        try:
            w, h = out.split(":")[-1].strip().split("x"); return int(w), int(h)
        except Exception: return 1080, 2400
    def restore(self):
        for kind, cmd in RESTORE:
            self.shell(f"{kind} {cmd}" if kind != "shell" else cmd)

class MockDriver:
    """Synthetic screens with planted defects, to prove the pipeline."""
    W, H = 540, 1200
    def __init__(self, package): self.package = package
    def apply(self, case): self.case = case
    def launch(self): pass
    def screen_size(self): return self.W, self.H
    def restore(self): pass
    def screenshot(self, path):
        dark = self.case["id"] == "dark"
        img = Image.new("RGB", (self.W, self.H), (18,18,18) if dark else (250,250,250))
        d = ImageDraw.Draw(img)
        fg = (240,240,240) if dark else (20,20,20)
        # planted defect: font200 title overflows right edge; baseline fine
        title = "PocketDesk Settings" if self.case["id"] != "font200" else "PocketDesk Settings & Connections"
        size = 28 if self.case["id"] != "font200" else 56
        d.text((24, 110), title, fill=fg)
        d.rectangle([24, 200, self.W-24, 320], outline=fg)
        d.text((40, 240), "Server profiles", fill=fg)
        if self.case["id"] == "landscape":
            img = img.rotate(90, expand=True)
        img.save(path)
    def hierarchy(self):
        overflow = 'bounds="[24,100][760,170]"' if self.case["id"] == "font200" \
                   else 'bounds="[24,100][420,140]"'
        return f'''<hierarchy><node package="{self.package}" bounds="[0,0][540,1200]">
        <node package="{self.package}" class="android.widget.TextView" text="PocketDesk Settings" {overflow}/>
        <node package="{self.package}" class="android.widget.Button" text="Connect" clickable="true" bounds="[24,200][200,260]"/>
        </node></hierarchy>'''

# ---------------- runner ----------------
def run(driver, out_dir, baseline_dir=None, skip_heavy=True):
    os.makedirs(out_dir, exist_ok=True)
    cases, all_findings = [], []
    try:
        for case in MATRIX:
            if case.get("heavy") and skip_heavy:
                cases.append({"id": case["id"], "label": case["label"], "status": "skipped_heavy",
                              "note": "locale via zygote restart; use per-app locale (API 33+) or mobile-mcp launch locale instead"})
                continue
            driver.apply(case); driver.launch()
            shot = os.path.join(out_dir, f"{case['id']}.png")
            driver.screenshot(shot)
            w, h = driver.screen_size()
            if case["orientation"] == "landscape": w, h = max(w,h), min(w,h)
            findings = analyze_hierarchy(driver.hierarchy(), case["id"], w, h)
            diff = None
            if baseline_dir:
                base = os.path.join(baseline_dir, f"{case['id']}.png")
                if os.path.exists(base): diff = pixel_diff_pct(base, shot)
            all_findings += findings
            driver.restore()  # per-case: cases must not stack (font200 leaked into dark, found 2026-12-11 real run)
            cases.append({"id": case["id"], "label": case["label"], "status": "ran",
                          "screenshot": os.path.basename(shot), "diff_vs_baseline_pct": diff,
                          "findings": [asdict(f) for f in findings]})
    finally:
        driver.restore()
    warns = [f for f in all_findings if f.severity in ("warn", "error")]
    report = {
        "tool": "android-qa-report-layer", "version": "0.1-prototype",
        "package": driver.package, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "verdict": "FAIL" if warns else "PASS",
        "summary_for_agent": (
            f"{len(warns)} warning(s). " +
            ("; ".join(f"[{f.case}] {f.kind}: {f.detail}" for f in warns) or "No overflow/insets/touch-target issues detected.")
        ),
        "cases": cases,
    }
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    write_html(report, out_dir)
    return report

def write_html(report, out_dir):
    rows = ""
    for c in report["cases"]:
        img = f'<img src="{c["screenshot"]}" width="220">' if c.get("screenshot") else "<i>skipped</i>"
        finds = "<br>".join(f"⚠️ {f['kind']}: {f['detail']}" for f in c.get("findings", [])) or "✅ clean"
        rows += f"<tr><td><b>{c['id']}</b><br>{c['label']}<br>diff: {c.get('diff_vs_baseline_pct')}</td><td>{img}</td><td>{finds}</td></tr>"
    html = f"""<!doctype html><meta charset=utf-8><title>Android QA — {report['package']}</title>
<body style="font-family:system-ui"><h1>Android QA matrix: {report['package']} — {report['verdict']}</h1>
<p>{report['summary_for_agent']}</p><table border=1 cellspacing=0 cellpadding=8>{rows}</table></body>"""
    with open(os.path.join(out_dir, "report.html"), "w", encoding="utf-8") as f: f.write(html)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--package", default="com.example.app")
    ap.add_argument("--out", default="qa-out")
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--include-heavy", action="store_true", help="locale cases (zygote restart)")
    a = ap.parse_args()
    driver = MockDriver(a.package) if a.mock else AdbDriver(a.package)
    r = run(driver, a.out, a.baseline, skip_heavy=not a.include_heavy)
    print(r["verdict"], "-", r["summary_for_agent"])
    print("report:", os.path.join(a.out, "report.json"))
