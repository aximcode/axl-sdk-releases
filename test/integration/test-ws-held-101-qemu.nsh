@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting serve-ws-held-101...
AxlTestNet.efi serve-ws-held-101
sleep.efi 1
