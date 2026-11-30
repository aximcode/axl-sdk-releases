@echo -off
set -v T cdh
probe.efi
probe.efi decoy
load console-device-hold.efi
probe.efi
echo %T%-arm-break
loop.nsh
echo %T%-after-loop
echo %T%-ping
sleep.efi 0.3
echo %T%-arm-busy
busy.nsh
echo %T%-after-busy
echo %T%-ping
sleep.efi 0.3
echo %T%-release
sleep.efi 0.5
probe.efi
echo %T%-end
