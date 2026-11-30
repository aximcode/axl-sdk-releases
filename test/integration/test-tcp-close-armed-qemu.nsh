@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

AxlTestNet.efi serve-tcp-close-armed graceful
AxlTestNet.efi serve-tcp-close-armed abortive
sleep.efi 1
