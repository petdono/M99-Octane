# M99 Octane

M99 Octane brings the MSI M99's hardware settings and direct USB lighting to OpenRGB on Windows. The plugin page controls DPI, polling rate and the RGB frame-rate limit. The firmware updater enables 11 independently addressable PWM groups and can restore the supported stock firmware.

[Download the Windows x64 ZIP](https://github.com/petdono/M99-Octane/releases/latest)

## Compatibility

| Component | Tested configuration |
| --- | --- |
| Mouse | MSI M99, USB ID `04D9:A09F`, Holtek HT68FB571 |
| Starting firmware | Supported stock 3.01, Direct PWM V2, or Direct PWM V3 |
| OpenRGB | [OpenRGB 1.1 for Windows x64](https://openrgb.org/releases.html), plugin API 5, Qt 6.8.3 MSVC |
| Package | `M99-Aux-Flasher.exe`, `M99DirectPWM.dll`, and `M99-Octane.exe` |

The flasher checks the connected firmware against known pages before writing. If it reports an unsupported variant, stop there. The mouse re-enumerates during firmware checks and updates. Use a second pointing device or your keyboard during the update, and leave the M99 plugged in until the flasher reports normal mouse mode.

## Install the firmware and plugin

1. Download the `Windows-x64.zip` package from the latest release and extract it. Close OpenRGB, Octane, the MSI mouse utility, and any older M99 RGB bridge.
2. Connect one supported M99. If the mouse already runs Direct PWM V3, skip to plugin installation. Otherwise, run `M99-Aux-Flasher.exe` and choose **Install 11-group firmware**. Wait for the message that the mouse is running **direct-v3** in normal mouse mode. **Check firmware** can identify the installed version without writing firmware.
3. Install [OpenRGB 1.1 for Windows x64](https://openrgb.org/releases.html). With OpenRGB closed, copy `M99DirectPWM.dll` to `%APPDATA%\OpenRGB\plugins`. Create the `plugins` folder if needed. You can also use **Settings → Plugins → Install Plugin** in OpenRGB.
4. Open or restart OpenRGB with the M99 connected. Use the **M99 Octane** tab for hardware settings. In **Devices**, select **MSI M99 Direct PWM**, then choose **Direct** mode. No SDK server or separate bridge process is required.

## Change lighting or mouse settings

- In OpenRGB, **Body** contains nine individually addressable groups. **Logo / wheel A** and **Logo / wheel B** are the two separately addressable indicator groups. Their physical order has yet to be confirmed, so use two different colors to identify them on your mouse.
- Cycling DPI shows the stock stage color on the two indicator groups for about three seconds, then restores the configured colors. The body groups keep their lighting during the DPI indication. The most recent color update to each auxiliary group is applied when the indicator ends.
- On the **M99 Octane** tab, use **Refresh** to read the active DPI stage and polling setting. You can select the active stage, apply a polling rate, or edit and apply a DPI table. The table starts as a factory-default draft because the mouse does not return the full table. **Load draft** and **Save draft** use the same JSON format as `M99-Octane.exe`. The button list shows factory assignments.
- Under **RGB streaming**, set **Maximum FPS** from 1 to 120. The default is 60 and changes are saved locally. The cap applies to this mouse, including OpenRGB effects and manual color updates. When updates arrive faster than the cap, the plugin sends the newest pending frame at its next opportunity. USB throughput and the effect's own frame rate can reduce the delivered FPS.

## Restore stock or troubleshoot

- **Restore stock**. Close Octane and OpenRGB, open the flasher, and choose **Restore stock**. Wait for normal mouse mode. Remove `M99DirectPWM.dll` from the plugin folder to remove the OpenRGB integration.
- **Mouse missing in OpenRGB**. Check that the firmware is `direct-v3`, the DLL is in the OpenRGB plugin folder, and OpenRGB is the Windows x64 1.1 build. After reconnecting the mouse, click **Refresh** on the **M99 Octane** tab.
- **Wrong colors or a duplicate device**. Disconnect the legacy M99 bridge from OpenRGB's **SDK Client** tab and close the old bridge process and MSI lighting utility.
- **Firmware update failed**. Check `%LOCALAPPDATA%\M99 Octane\firmware-flash.jsonl` and include the error when opening an issue. The updater verifies each written page and attempts to restore changed pages if a write fails. If the flasher reports that rollback failed, retain the log and avoid repeating the update blindly.

## Build from source

Install Python 3 with Tk and the project dependencies. Use the commands below to preview Octane or package the two Python executables.

```powershell
python -m pip install -r requirements.txt pyinstaller
python m99_octane.py --demo
python -m PyInstaller --onefile --windowed --name M99-Octane m99_octane.py
python -m PyInstaller --onefile --name M99-Aux-Flasher --add-data "m99-native-pages.json;." m99_native_flasher.py
```

To build the DLL, use a Visual Studio x64 Developer Command Prompt and Qt 6.8.3 MSVC. Build against the headers from [OpenRGB commit 8e16de2](https://gitlab.com/CalcProgrammer1/OpenRGB/-/commit/8e16de27858cf2be6af54a33ce003df74cb9fd3e).

```bat
openrgb-m99-plugin\build.cmd "C:\Qt\6.8.3\msvc2022_64" "C:\src\OpenRGB"
```

`m99-native-pages.json` contains the version-specific pages and read-only identity checks used by the flasher. `build_m99_aux_pwm.py` contains the V3 patch builder. It verifies the SHA-256 of a locally obtained stock application readback before building. The complete stock firmware image is kept outside the repository.

The OpenRGB plugin is licensed under [GPL-2.0-or-later](openrgb-m99-plugin/LICENSE). This is an independent project for the MSI M99.
