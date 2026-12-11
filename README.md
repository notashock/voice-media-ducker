# Voice-Activated Intelligent Media Ducking & Auto-Pause Service for Windows

An intelligent Windows background utility that detects local human speech via microphone and smoothly ducks (attenuates) background media (Spotify, Chrome YouTube/Netflix, VLC, games), while:
1. **Extended Conversation Auto-Pause & Resume**: If speech continues past a threshold (e.g. 4.0s), it silently pauses the media playback via Windows System Media Transport Controls (GSMTC). Once continuous silence returns, it resumes playback at ducked volume and smoothly ramps back to 100%.
2. **S-Curve (Cosine Smoothstep) Volume Easing**: Replaced abrupt linear jumps with cinema-grade cosine easing ($p = \frac{1 - \cos(\pi \cdot t)}{2}$), eliminating audio pops and clicks.
3. **Transient Acoustic Debouncing**: Rejects sharp desk bumps, mouse clicks, and typing sounds (requires 3 consecutive speech frames ~96ms before triggering).
4. **Deep Standby Mode (0% CPU)**: When no media is playing, the service automatically suspends microphone capture and VAD neural inference, releasing the Windows microphone indicator and dropping CPU to absolute zero until playback begins.
5. **System Wake & Logon Autostart**: Installs cleanly via Windows Task Scheduler (`scripts/install_autostart.bat`) to run silently via `pythonw.exe` without console windows, starting automatically on logon and waking on system resume.
6. **Acoustic Echo Rejection**: Dual-stream WASAPI capture (Mic + Speaker Loopback) ensures speaker audio never triggers false ducking.
7. **Call App Protection**: Microsoft Teams, Zoom, Slack, Discord, and active browser calls (Google Meet / Teams Web via Windows microphone registry detection) are never ducked.

---

## Quick Start

### 1. Launch Live Visual Debugger
Double-click `run_debug.bat` or run:
```powershell
.\.venv\Scripts\python.exe main.py --debug
```
Displays live ASCII VU meters for Mic, Loopback, Neural VAD confidence %, conversation state (`IDLE`, `DUCKED`, `PAUSED`, `HOLD`), and echo rejection status.

### 2. Launch Background Service
Double-click `run_background.bat` or run:
```powershell
.\.venv\Scripts\pythonw.exe main.py --run
```
Runs completely in the background without any visible console window.
Logs are written to `logs/voice-media-ducker.log` (rotated at ~1 MB, see the `logging` section of `config.yaml`), so you can check what the service did while it was running silently.

### 3. Autostart on Windows Logon & Wake
Run `scripts/install_autostart.bat` (or PowerShell `scripts/install_autostart.ps1`).  
To remove autostart, run `scripts/uninstall_autostart.bat`.

### 4. Push to GitHub
Run `scripts/setup_github.bat` to initialize Git and push the repository to your GitHub account.

---

## Configuration (`config.yaml`)

```yaml
audio:
  sample_rate: 16000
  frame_samples: 512          # 32ms at 16kHz
  duck_level: 0.20            # Lower background media to 20%
  attack_ms: 100              # Ramp-down transition time
  release_ms: 600             # Gentle ramp-up transition time
  min_conversation_hold_ms: 3000 # Minimum conversation duck duration (3.0s)
  silence_exit_ms: 3000       # Uninterrupted continuous silence required to exit conversation
  idle_gate_rms: 0.004        # Zero-CPU threshold (bypasses ONNX/FFT when room is quiet)
  vad_threshold: 0.35         # Neural voice activity confidence threshold (0.0 to 1.0)
  energy_threshold: 0.012     # Minimum RMS voice threshold for room acoustics
  speaker_bleed_factor: 0.15  # Expected acoustic transfer from speakers to laptop mic
  debounce_frames: 3          # Consecutive speech frames (~96ms) to trigger ducking
  curve_type: "scurve"        # Volume ramp easing: "scurve" (smooth cosine) or "linear"

media_control:
  enabled: true               # Auto-pause media on extended conversation
  pause_after_speech_ms: 4000 # Pause media if conversation exceeds 4.0 seconds
  resume_after_silence_ms: 3000 # Continuous silence required before resuming playback

standby:
  enabled: true               # Suspend audio capture and VAD when no media is playing (0% CPU)
  idle_timeout_sec: 5.0       # Seconds of no media sound before entering deep standby
  poll_interval_sec: 2.0      # Standby check interval to detect new media playback

exceptions:
  # Dedicated call apps that will NEVER be ducked
  call_processes:
    - "ms-teams.exe"
    - "Teams.exe"
    - "zoom.exe"
    - "CptHost.exe"
    - "slack.exe"
    - "discord.exe"

  # Browser processes checked for active microphone capture (Google Meet / Web calls)
  browser_processes:
    - "chrome.exe"
    - "msedge.exe"
    - "firefox.exe"
    - "brave.exe"
    - "opera.exe"

  protect_system_sounds: true
```

---

## Testing

Run the automated test suite:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Tests cover:
- State machine debouncing, conversation hold, and GSMTC auto-pause/resume lifecycle.
- S-curve cosine volume easing gradient and endpoints.
- Windows Media Transport Controls (GSMTC) session queries, pause, and play.
- Acoustic echo rejection and Silero neural voice activity detection.
