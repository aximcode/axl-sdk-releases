@echo -off
connect -r
sleep.efi 1
ifconfig -s eth0 dhcp
netinfo.efi wait
AxlTestNet.efi serve-free-in-handler
sleep.efi 1
