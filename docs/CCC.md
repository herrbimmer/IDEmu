# E60 CCC desktop HMI on Windows

This experimental environment runs the Java HMI from a local E60 CCC software image on a desktop JVM. It uses IDEmu's environment list, display and controller. The guest OS and physical head unit are not emulated.

## Prepare a local environment

Use Windows x64, Python 3.12 or newer, a 64-bit JDK 17 and MinGW-w64 GCC. Run from the repository root in PowerShell. Only use trusted firmware you have permission to run. The HMI executes locally with your user permissions.

Place your extracted PRG_IMGR.TAR and DATA_CK.TAR in one directory for Simplified Chinese. For English use DATA_GB.TAR and en_GB (untested). The program archive must contain lib/vm/lib/core.jar, lib/vm/lib/awt.jar and data/fwdir/bundles/3/jars/0/bundle.jar at its root.

    $env:IDEMU_CCC_JAVA_HOME = 'C:\Program Files\Java\jdk-17'
    python tools/ccc/prepare.py D:\CCC --language zh_CN
    python -m idemu gui

Use --gcc with the absolute path to gcc.exe if it is outside PATH. The preparation script copies the two archives into environments/e60-ccc and builds the local Java and JNI adapters there. It refuses to overwrite an existing environment. Keep the JDK available for each cold start.

## Try the controller

Choose BMW E60 CCC and start it. Press the controller to accept the introductory screen. Tilt up for Communication. Press Menu to return, then press the controller to open Settings. Use the rotary control to move the selection. The display is 640 × 240 and has no touch input.

![E60 CCC home](screenshots/ccc/home.png)
![Communication with no phone connected](screenshots/ccc/communication.png)
![Settings](screenshots/ccc/settings.png)

## Scope

The bridge publishes RGB frames and sends controller events over loopback. It adapts the legacy image loader and skips the native splash call in a working copy. The MOST adapter reports no connected devices. Phone, audio, navigation, vehicle data, coding and snapshots are unavailable. Missing native services can log JNI errors in environments/e60-ccc/logs/console.log. The Communication page stays on the waiting screen.

Run the firmware-free checks with python -m unittest discover -s tests -p test_ccc.py.
