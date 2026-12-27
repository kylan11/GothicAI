# Gothic AI on Linux

**Preview build.** GitHub built this archive from the repository and ran automated checks. You do not need a compiler or source code. Gameplay, graphics, audio, microphone input and voices have yet to be tested on a physical Linux machine. See [Troubleshooting](#troubleshooting) if you run into problems.

## Requirements

- 64-bit Linux on x86-64 with glibc 2.35 or later. This includes Ubuntu 22.04+, Debian 12+, Fedora 36+, SteamOS 3 and similar distributions. Check your glibc version with `ldd --version`.
- A graphics driver with Vulkan support (`libvulkan.so.1`). Use Mesa for AMD or Intel, or the NVIDIA driver for NVIDIA cards.
- Gothic II Gold with Night of the Raven installed through Steam in English, Polish or Russian. A Proton installation works too. Gothic AI only reads its game files.
- The launcher detects the installation language automatically. To change only the AI conversation language, set `game.language` or `GAME_LANG` to `en`, `pl` or `ru`. Original dialogue, voice samples and saves stay with the installed edition. [Polish voice verification](https://github.com/kaifaty/GothicAI/issues/2077) is ongoing.
- A ChatGPT subscription for NPC dialogue. The default speech providers use an Inworld key. This fork also supports [local speech on Linux](docs/launcher.md#local-speech-on-linux) with Voxtral and VoxCPM2.
- Internet access for the initial downloads and for ChatGPT responses during play.
- A microphone and PortAudio. Install it with `sudo apt install libportaudio2` (Ubuntu or Debian), `sudo dnf install portaudio` (Fedora) or `sudo pacman -S portaudio` (Arch). Without PortAudio the game runs, but NPCs cannot hear you.

## First-time setup

**For English**, follow [Build and run the game](CONTRIBUTING.md#build-and-run-the-game) in this fork. After building, skip the archive downloads and run step 3 from the repository root. The launcher prepares the data on first launch. Older upstream archives lack the English importer.

1. Download `GothicAI-linux-x64-….tar.gz`, `GothicAI-linux-x64-…-tools.tar.gz` and `SHA256SUMS` from the same [release](https://github.com/kaifaty/GothicAI/releases). Verify the files with `sha256sum --check --ignore-missing SHA256SUMS` and extract the archives into separate directories.
2. In a terminal, switch to the extracted `GothicAI-linux-x64-…-tools` directory. Prepare the game data using the path to your clean Gothic II installation.

   ```bash
   ./OpenGothic/build/opengothic/content-convert resolve "/path/to/Gothic II"
   ```

   This takes a few minutes. The prepared data and videos are stored in `~/.cache/gothic-ai/base`.
3. Switch to the game directory and run `./Setup-GothicAI.sh --game-dir "/path/to/Gothic II"` with the same path. For [local speech](docs/launcher.md#local-speech-on-linux), add `--local-speech /path/to/audiocpp_server` to skip the Inworld key prompt. Setup checks Vulkan and PortAudio, prepares the services and opens a browser for ChatGPT sign-in.
4. Close the terminal when you see “Готово” (Done).

Gothic AI itself needs no administrator privileges and installs nothing system-wide. If Vulkan or PortAudio is missing, `Setup-GothicAI.sh` shows the install command for your distribution.

## Playing

- Run `./Start-GothicAI.sh` from the Gothic AI directory. Keep the terminal open while playing. It runs the AI services, which stop automatically when the game exits. Use `./Start-GothicAI.sh --new` to start a new game.
- Click an NPC and wait for the dialogue choices. Hold **T** to speak, or tap **T** to type and press Enter. Questions go to the person in the dialogue, even when you mention somebody else.
- Say a visible option to play the original scene. With a local model you can also ask in your own words. For example, “Which way to Khorinis?” can select “How can I get to the city?” The game applies the same quest effects and rules for repeating a topic as when you click. For options with a price in parentheses, stage directions and menu controls like END, click or say the full line.
- If there is no clear match, the NPC can answer freely and use their usual tools. Both kinds of replies use the game's subtitle panel. You can still click any available choice.
- Press **Esc** or right-click to skip the current line. The NPC continues with the next line. To interrupt the answer and ask something else, use **T**. Outside the dialogue menu, put your weapon away before skipping an AI reply.
- To have an NPC lead, ask “Can you take me to the cave?” Check the destination in the offer window and press **Y** to accept, even for a free trip. To lead the way yourself, ask “Can you follow me?” Once the NPC agrees, exit the dialogue menu so you can both move.
- To sell an item, keep it in your inventory and name it when you speak. Check both sides of the offer window. **Y** accepts the exchange and **N** declines it. A spoken price alone transfers nothing.
- Accept a job with **Y** in the offer window. You can then check the objective, deadline and promised reward in the quest log. Return to the NPC to collect payment. A spoken agreement alone doesn't start a job.
- Outside dialogue, **T** still works while moving, fighting or addressing a group.
- The game automatically reads the prepared data linked to the selected Gothic II directory.
- After setup, you can play without a browser.

## Troubleshooting

- **Missing `libvulkan.so.1` during setup or no game window.** Install your distribution's Vulkan driver for your GPU. Check it with `vulkaninfo --summary` from the `vulkan-tools` package.
- **A `GLIBC_2.3x` error.** Your distribution is too old. Use glibc 2.35 or later.
- **NPCs cannot hear you.** Run `./Check-Microphone.sh` from the Gothic AI directory. It checks PortAudio, the default input device and support for the game's audio format (16 kHz, 1 channel, `int16`); it records nothing, changes no settings and does not check volume, signal level or speech recognition. Normal launch without a microphone continues to work.
- **Mods installed in Gothic II.** If there are extra `.vdf` archives under `Data`, point setup to a clean copy with `./Setup-GothicAI.sh --game-dir "path to Gothic II"`. Linux has no separate command for creating a mod-free profile yet.
- **Changing your Inworld key.** Run `./Setup-GothicAI.sh --change-key`.
- **Other problems.** Each run writes logs to `~/.local/state/gothic-ai/logs`. Describe the problem in a [GitHub issue](https://github.com/kaifaty/GothicAI/issues) and attach the terminal output and logs from the last run.
