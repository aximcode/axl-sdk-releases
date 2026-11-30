@echo -off
stderr-stale.efi
# The service's 70 lines run from 1 s to 8 s after it starts.
stall 10000000
echo STALE_TYPE
type t.txt
echo STALE_DONE
