@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Network status:
ifconfig -l
sleep.efi 1

echo Starting HTTP server...
AxlTestNet.efi serve
