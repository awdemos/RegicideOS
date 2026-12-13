# Hyperframes Composition Brief: RegicideOS

## Objective
Create a short launch-style brag video for RegicideOS.

## Output
- Composition directory: /var/home/a/code/RegicideOS/brag-output-2026-12-08-074024/composition/
- Rendered video: /var/home/a/code/RegicideOS/brag-output-2026-12-08-074024/brag.mp4
- Format: landscape — 1920x1080 @30fps
- Duration: 20s

## Source Material
- Project root: /var/home/a/code/RegicideOS
- Primary files read: README.md, STATUS.md, regicideos.com/dist/index.html, style.css, screenshots
- Product name: RegicideOS
- Tagline / strongest claim: "AI-native. Rust-first. Immutable Linux."
- Key UI moment: terminal boot log card (from regicideos.com hero)
- Copy that must appear verbatim:
  - "AI-native · Rust-first · Immutable Linux"
  - "REGICIDE"
  - "regicideos.com"
  - "Read-only Btrfs root" / "COSMIC desktop" / "SHA256-verified ISOs"

## Creative Direction
- Tone preset: cinematic
- Creative direction: boot-log drama, forensic-audit energy
- Interpretation: fast motion, big confident type, terminal aesthetic, restrained audio
- Angle: RegicideOS as a system that refuses to trust itself
- Hook: boot log lines typing in, `[  OK  ]` each line
- Outro: REGICIDE wordmark + regicideos.com
- Avoid: generic SaaS language, abstract filler, chaotic strobing

## Visual Identity
- Background: #0b0b0c
- Text: #f2f0ed
- Accent: #ff4653 (deep #8c1f27)
- Muted: #97928d
- Panel: #141415, line: #262627
- Display font: system sans (Segoe UI/Roboto/-apple-system), tight tracking
- Body font: mono (ui-monospace stack)
- Visual references: homepage hero terminal card; dark grid background with red radial glow

## Storyboard
1. Boot log — 0.0–3.6s — black bg, header `tty1 — regicideos`, lines typing in with key ticks
2. Name reveal — 3.6–8.0s — `REGICIDE OS` slams in, tagline below, red underline sweep
3. Facts — 8.0–13.0s — three facts one by one with red accent bar, held progressively
4. Audit — 13.0–17.0s — terminal card: `regidicedb verify agent.db` → OK lines
5. Outro — 17.0–20.0s — REGICIDE wordmark + regicideos.com, fade out

## Audio
- Audio role: low cinematic bed + sparse motion-matched SFX
- Music: assets/music/happy-beats-business-moves-vol-11-by-ende-dot-app.mp3
- Music treatment: low under boot log, swells on name reveal (~3.70s), ducks under final wordmark, fade-out last 1.5s
- Music cue guidance: strong cues 3.70 / 5.80 / 8.96 / 12.65 / 17.91 — name reveal → ~3.70, facts → ~12.65, wordmark → ~17.91
- Audio-reactive treatment: subtle; RMS/bass breathes on red accent glow only
- Audio-coupled moments: boot lines key ticks; facts impact sounds; wordmark deep impact
- SFX selection guidance: keyboard/impact/interface files; choose after animation exists
- Audio files: music copied to assets/music/; SFX copied after selection

## Hyperframes Instructions
Build a single composition/index.html with data-* timing. Do not write a SPEC.md.
Run `npx hyperframes check` before render; fix all errors. Render delivery quality to ../brag.mp4.
