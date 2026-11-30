@echo -off
connect -r
sleep.efi 1
ifconfig -s eth0 dhcp
netinfo.efi wait
AxlTestNet.efi %1 %2
sleep.efi 1
