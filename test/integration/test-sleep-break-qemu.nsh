@echo -off
for %a run (1 12)
  echo BRK-ITER-%a
  sleep.efi 5
endfor
echo BRK-NOT-REACHED
