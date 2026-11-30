@echo -off
set -v T cdh
load console-device-hold.efi
echo %T%-%1
sleep.efi 1
echo CDRF-SCRIPT-DONE
