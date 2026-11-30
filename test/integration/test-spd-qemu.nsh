@echo -off
load SmbusHcShim.efi
memspd.efi list
memspd.efi show 0x50
