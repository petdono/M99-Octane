# M99 Octane and native OpenRGB support

This Windows x64 package supports the MSI M99 with USB ID `04D9:A09F`, an HT68FB571 controller, and the supported 3.01 firmware. It includes the Octane hardware settings app, the V3 firmware updater, and an OpenRGB plugin built for OpenRGB 1.1 Windows x64 with plugin API 5 and Qt 6.8.3 MSVC.

## Install

1. Extract the ZIP and close OpenRGB, Octane and any older M99 lighting program. Run `M99-Aux-Flasher.exe` and choose **Install 11-group firmware**. The same utility can identify the firmware or restore stock. The mouse disconnects briefly during checks and updates.
2. Copy `M99DirectPWM.dll` into `%APPDATA%\OpenRGB\plugins` and open OpenRGB with the mouse plugged in. OpenRGB also accepts the DLL through **Settings → Plugins → Install Plugin**.
3. In **Devices**, select **MSI M99 Direct PWM**. Choose **Direct** and use the zone and LED controls. The plugin sends colors directly over USB and works with OpenRGB effects.
4. Open the **M99 Octane** tab to select an active DPI stage, apply a DPI table or polling rate, and load or save Octane JSON drafts. Use **Refresh** to read the current setting or reconnect the mouse. The standalone `M99-Octane.exe` is also included.

Set **RGB streaming → Maximum FPS** on the Octane tab. The limit is saved locally, applies only to the M99, and accepts 1–120 FPS with a default of 60. OpenRGB can submit frames faster than the limit. The plugin keeps the latest pending frame.

The plugin exposes nine **Body** groups and two independently controlled **Logo / wheel** zones. The A/B labels describe USB channel order. Their physical logo/wheel assignments still need visual confirmation. Cycling DPI displays the stock stage color for about three seconds, then restores the requested auxiliary colors. Color updates received during that time are applied when the indicator ends.

If the mouse is already running Direct PWM V3, replace the DLL and restart OpenRGB to upgrade the plugin. The current firmware works with this release.

## Build from source

Build the plugin in a Visual Studio x64 developer command prompt with `build.cmd <Qt-root> <OpenRGB-source>`. The verified host uses OpenRGB commit `8e16de27858cf2be6af54a33ce003df74cb9fd3e`. The plugin is distributed under GPL-2.0-or-later. Its source and license are under `Source/openrgb-m99-plugin`.

The Python apps use the `Source/requirements.txt` dependencies. The firmware updater takes `install`, `check` or `restore-stock` as a command-line argument and uses `m99-native-pages.json` beside its source. To rebuild its executable with PyInstaller, bundle that JSON at the executable's internal root using `--add-data "m99-native-pages.json;."`.
