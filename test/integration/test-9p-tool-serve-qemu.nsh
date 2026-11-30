@echo -off
# %1 the guest port, %2 the serve window, %3 the stopped window (seconds).
# The export trees are on the test's own FAT stick (TEST_DISK2), found by its
# marker: its fsN: is not the same booted and on a lease.

echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

set -v P9VOL none
for %v in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9
  if exist %v:\p9mark.txt then
    set -v P9VOL %v:
  endif
endfor
echo TOOL-VOLUME %P9VOL%

echo TOOL-SERVE
9p.efi serve %P9VOL%\9pexport --port %1 --detach
echo TOOL-STATUS-1
9p.efi status
echo TOOL-STATUS-1-DONE
9p.efi status -n 0
echo TOOL-STATUS-N0-DONE
echo TOOL-SERVE-READY
sleep.efi %2
9p.efi serve-stop
9p.efi status
echo TOOL-STOPPED
sleep.efi %3
echo TOOL-FG-SERVE
9p.efi serve %P9VOL%\9pexport-fg --port %1
echo TOOL-FG-NOT-REACHED
