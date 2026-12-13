# Brag Plan: RegicideOS

## What is this app?
RegicideOS is an AI-native, Rust-first, immutable Gentoo-based Linux distribution: read-only Btrfs root, COSMIC desktop, atomic offline-verified updates, and a Dagger/Catalyst pipeline that produces SquashFS + QCOW2 + live ISOs with SHA256 checksums.

## The angle
A brag about a system that refuses to trust itself. The joke: an OS built like a red-team drill — every stage of the build is "verified", and the site says so in plain language. Visual: a boot log that reads like a forensic audit.

## Hook (first 2-3 seconds)
Black screen. A mono terminal cursor. Lines of boot output stream in fast, one per ~0.5s, each ending `[  OK  ]`. Red cursor blinking. Text: nothing yet — the log IS the hook.

## Key moments (the middle)
- Boot log completes → the name lands: REGICIDE OS, with tagline "AI-native. Rust-first. Immutable Linux."
- Three facts, revealed one by one with card sounds and a red accent bar:
  1. "Read-only Btrfs root, stateful data on separate subvolumes"
  2. "COSMIC desktop · atomic verified updates"
  3. "Published live ISOs — split chunks + SHA256 checksums"
- Checksum moment: terminal line `regidicedb verify agent.db` → `[  OK  ] audit: statement log contiguous` / `[  OK  ] snapshot: SHA256 manifest verified`

## Outro / punchline
Big "REGICIDE" wordmark, red slash, then regicideos.com in mono. Hold ~2s. End card.

## User flow worth showing
Boot → verify → trust: boot log (entry) → facts (what it is) → audit verification (result). This is a terminal-driven flow, so a terminal recreation is the "user flow".

## Tone
- Preset: cinematic
- Creative direction: boot-log drama; forensic-audit energy, restrained
- Interpretation: fast motion, big confident type, terminal aesthetic; restrained restraint on audio; nothing chaotic

## Format: landscape — 1920x1080 @30fps
## Duration: 20s

## Visual identity (from regicideos.com)
- Background: #0b0b0c (bg), panels #141415, lines #262627
- Text: #f2f0ed; muted #97928d; dim #6b6662
- Accent: #e8333f / #ff4653 (red), deep #8c1f27
- Display font: sans (-apple-system/Segoe UI/Roboto stack), tight letter-spacing (-0.035em)
- Body font: mono (ui-monospace stack) for terminal/log lines
- Strongest visual element: the terminal card on the homepage

## Share copy (draft)
RegicideOS: an immutable Linux you can read, build, and verify. Boot log, verified snapshots, published ISOs — built in the open. regicideos.com

## Audio direction
- Role: low cinematic bed + sparse motion-matched SFX
- Music: happy-beats-business-moves-vol-11 (109.96 BPM-ish, strong cues at 3.70 / 5.80 / 8.96 / 12.65 / 17.91s)
- Music treatment: starts under boot log low, swells on name reveal at ~3.5s, ducks slightly under final wordmark, fade-out in last 1.5s
- Music cue guidance: strong cues 3.70 / 5.80 / 8.96 / 12.65 / 17.91 — lock the name reveal to ~3.70 and the checksum audit to ~12.65
- Audio-reactive treatment: subtle; music RMS/bass breathes on the red accent glow only
- SFX posture: sparse; key ticks for the boot log, card/impact cue for the name, one solid impact for the final wordmark
- Audio-coupled moments: boot lines tick; facts reveal with impact sounds; wordmark with one deep impact
- Restraint rule: no waveform/equalizer visuals; no strobing; text always fully readable

## Storyboard

### Scene 1 — Boot log — 0.0–3.6s
Black bg, top-left small mono header `tty1 — regicideos`. Lines type in fast (~0.4s apart):
`root@regicide:~# boot --verbose`
`[  OK  ] kernel: Linux, read-only root`
`[  OK  ] mount: Btrfs subvolume verified`
`[  OK  ] integrity: SHA256 manifest clean`
Audio-coupled: key tick per line
Transition: hard cut → Scene 2

### Scene 2 — Reveal — 3.6–8.0s
NAME slams in: `REGICIDE OS` (huge, tight tracking), tagline below: `AI-native · Rust-first · Immutable Linux`. Red accent underline sweeps left→right.
Sequential: name (0.3s in) → tagline (0.2s later) → underline sweep
Audio-coupled: impact on the name at ~3.70s strong cue
Transition: fade/slide → Scene 3

### Scene 3 — Facts — 8.0–13.0s
Three facts revealed one by one, each with red bar + mono label, held on screen progressively:
1. `Read-only Btrfs root · stateful data on separate subvolumes`
2. `COSMIC desktop · atomic verified updates`
3. `Published live ISOs · split chunks + SHA256 checksums`
Sequential: ~1.2s apart, last held ~2s.
Audio-coupled: card/impact sound per reveal
Transition: hard cut → Scene 4

### Scene 4 — Audit — 13.0–17.0s
Terminal reappears, centered card (dark panel, red border). Lines type in:
`regidicedb verify agent.db`
`[  OK  ] audit: statement log contiguous`
`[  OK  ] snapshot: SHA256 manifest verified`
Audio-coupled: key ticks; one impact on the final OK
Transition: fade → Scene 5

### Scene 5 — Outro — 17.0–20.0s
`REGICIDE` wordmark with red slash, `regicideos.com` underneath in mono. Hold 2.5s, then fade.
Audio-coupled: deep impact on wordmark (strong cue 17.91s)
Transition: fade out

**Music mood for this video:** low cinematic bed, up-tempo energy, fade-out at end
**Audio summary:** sparse boot-tick bed builds into a confident accented reveal, holds through facts, settles into a final wordmark impact.
