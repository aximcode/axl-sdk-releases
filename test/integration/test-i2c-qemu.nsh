@echo -off
load SmbusHcShim.efi
echo === LIST ===
i2c.efi list
echo === PROBE ===
i2c.efi probe --read 0
echo === GET ONE ===
i2c.efi get 0 0x50 0x02
echo === GET RANGE ===
i2c.efi get 0 0x50 0x00 16
echo === DUMP ===
i2c.efi dump 0 0x50
echo === SET REFUSED ===
i2c.efi set 0 0x50 0x00 0xAA
echo === DONE ===
