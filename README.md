# Android QA Report Layer — Line 2 prototype (2026-12-11)

**Positioning:** not another driver. A release-gate QA report that rides on
free drivers (mobile-mcp / agent-device / adb): one command → screenshot
matrix → deterministic findings → `report.json` an agent can act on +
`report.html` a human can eyeball.

## Driver API evaluation (verified Dec 11, 2026 from upstream docs)

| Capability | mobile-next/mobile-mcp (~11k★, Apache-2.0) | callstack/agent-device (~5.6k★, MIT) |
|---|---|---|
| Interface | MCP only (`npx @mobilenext/mobile-mcp`) | CLI + MCP (`agent-device mcp`) + typed Node API |
| Install/launch/terminate app | ✅ `mobile_install_app/launch_app/terminate_app` | ✅ `open <app> --platform android` session |
| Screenshot | ✅ `mobile_take_screenshot/save_screenshot` | ✅ `screenshot <path>` |
| Accessibility snapshot | ✅ `mobile_list_elements_on_screen` | ✅ `snapshot -i` with `@eN` refs, settle-diffs |
| Tap/type/swipe | ✅ coordinate + ref | ✅ `press/fill` by ref/selector |
| Orientation | ✅ `mobile_set_orientation` | via device controls (not headline) |
| Launch locale | ✅ `mobile_launch_app` locale param | ❌ not documented |
| **Font scale / dark mode / density / system locale** | ❌ **no tool** | ❌ **no tool** |
| Logs/crash evidence | limited | ✅ logs, traces, crash, video, replay `.ad`, Maestro export |
| Requirements | adb + emulator/device | Node ≥22.12, adb; `agent-device doctor` |

Sources: https://github.com/mobile-next/mobile-mcp ,
https://github.com/callstack/agent-device , https://docs.expo.dev/agents/agent-device/

**Conclusion:** both give agents *hands*; neither gives a *verdict*. The matrix
axes that break real apps (200% font, dark, small screen, locale length,
insets) are not exposed by either — they must be toggled via adb
`settings/cmd/wm`. That gap is the product. Interaction/navigation between
screens should be delegated to agent-device (best snapshot/evidence) or
mobile-mcp (launch-locale); we own matrix + heuristics + report.

## Orchestration design

```
qa_matrix.py --package com.x.app [--baseline prev-run/]
  for case in [baseline, font200, dark, landscape, locale_zh, locale_es, small_screen]:
      save device state → apply toggles (adb settings/cmd/wm)
      relaunch app (monkey / mobile-mcp launch w/ locale)
      screencap + uiautomator dump
      heuristics: horizontal overflow · status-bar (insets) overlap ·
                  nav-zone content · small touch targets
      pixel-diff vs baseline run (% changed)
  restore ALL state (font 1.0, night no, wm reset, rotation auto)  ← finally{}
  emit report.json (verdict + summary_for_agent + per-case findings)
       report.html (screenshot grid)
```

Key design decisions:
- **Deterministic findings first, vision second.** Overflow/insets/touch-target
  come from hierarchy bounds — zero image tokens, no hallucination. Agent reads
  `summary_for_agent`, fixes, re-runs. Screenshots are evidence, not the check.
- **Insets is checked, not toggled.** Edge-to-edge breakage = app content bounds
  inside status/nav bar zones, detectable in every case.
- **Locale is the heavy axis.** System locale needs zygote restart (~20s, state
  risk). Preferred: per-app locale (Android 13+ `cmd locale set-app-locales`)
  or mobile-mcp's launch-locale param. Prototype skips heavy cases by default.
- **State restore in `finally`** — a QA tool that leaves the dev's phone at
  200% font in Spanish gets uninstalled. This is a trust feature, market it.
- **Diff threshold:** report % changed; >2% on same case vs baseline = flag for
  human/agent eyeball, not auto-fail (dynamic content noise).

## Prototype status — honest

Built: `prototype/qa_matrix.py` (stdlib + Pillow), mock mode verified on VM:
planted 200%-font overflow caught → `FAIL - [font200] horizontal_overflow…`,
baseline re-run diff 0.0%, report.json/html generated (`prototype/demo-out/`).

**Not yet run on a real device.** This VM has no adb/emulator; Jian's PC adb
checked Dec 11 12:01 PT — daemon up, **no device/emulator attached** (did not
boot the TCG emulator for a prototype check: ~9 min boot + fan). The adb
toggle commands are standard (`settings put system font_scale`,
`cmd uimode night`, `wm density/size`, `user_rotation`) but unproven in this
code path — first real run is the demo-or-park gate.

## Demo script (30s video, when emulator is up)

1. `agent-device doctor` / boot emulator `petal`, install PocketDesk APK.
2. `python qa_matrix.py --package com.huaban28.pocketdesk --out run1`
3. Open `report.html`: 5 screenshots side by side, font200/dark/landscape.
4. Show `report.json` `summary_for_agent` pasted to Claude Code → it fixes.
5. Re-run with `--baseline run1` → diff % + verdict flip. Hook line:
   「Claude 看不见手机，我给它装了质检报告」.

## Feasibility verdict

- **Build: feasible, 2–3 weeks solo** for sellable v1 (real-device hardening,
  per-app locale, multi-screen flows via agent-device refs, MCP wrapper so
  Claude/Codex can call `run_qa_matrix` as one tool, Windows installer path).
- **Risks:** emulator flakiness + OEM skins (support tail), diff noise,
  mobile-mcp/agent-device shipping a matrix feature (they have distribution;
  our edge is report quality + zh docs + Windows-first + Jian's proof posts).
- **Gate:** demo on real emulator must produce a report the free tools don't.
  If font/dark/locale toggles prove flaky on Windows emulator, park — do not
  sink weeks into driver plumbing.
- Price anchor unchanged: $49 founding lifetime; free GitHub core = baseline+
  font200 only, paid = full matrix + diff + MCP tool + updates.


## Waitlist

Want launch/update news? [Join the waitlist](https://petalworks.pages.dev/waitlist/?product=other&source=github-android-qa) — one welcome email, then only real news. No spam, unsubscribe anytime.
