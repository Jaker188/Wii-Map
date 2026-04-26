# Wii Remote Keyboard Mapper

Maps Wii Remote buttons to keyboard inputs using **Windows SendInput API** for full game/emulator compatibility.

## Setup
1. Pair Wii Remote via Windows Bluetooth (hold 1+2) https://www.youtube.com/watch?v=qA-KlV60rR4
2. `pip install -r requirements.txt`
3. `python main.pyw`

## Build EXE
```
pip install pyinstaller
pyinstaller --onefile --windowed --name WiiMap --icon wii-remote.ico main.pyw
```

## Rebuild After Changes
Use the project script to regenerate the executable from the latest code:
```
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

## Config File
- Saved to `%APPDATA%\\wii_mapper_config.json` (or `~\\.wii_mapper_config.json` if APPDATA is unavailable)

## Key Features
- **SendInput API**: Low-level keyboard simulation that works in games and emulators
- **Profile system**: Save multiple button configurations
- **Visual mapper**: Click buttons on the Wii Remote to assign keys
- **ESC to unbind**: Press Escape during assignment to clear a binding

## Troubleshooting
- **Emulator not detecting keys?** Run the app as Administrator
- **Wii Remote not connecting?** Re-pair via Windows Bluetooth settings (hold 1+2)
