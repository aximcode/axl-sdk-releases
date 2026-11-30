@echo -off
echo SLEEP-READY
sleep.efi 2
echo SLEEP-GO
sleep.efi 3
echo SLEEP-DONE rc=%lasterror%
stall 3000000
echo STALL-DONE
sleep.efi 1
echo SUM-GO
sleep.efi 1500ms 1.5
echo SUM-DONE
sleep.efi 1
echo ZERO-GO
sleep.efi 0
echo ZERO rc=%lasterror%
echo NOARG-BEGIN
sleep.efi
echo NOARG rc=%lasterror%
echo BADARG-BEGIN
sleep.efi 2x
echo BADARG rc=%lasterror%
echo VERDICT-BEGIN
sleep.efi --verdict 0
echo VERDICT-END
echo SCRIPT-END
