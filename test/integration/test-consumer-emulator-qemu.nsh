@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting consumer-emulator (serve-hazard-driver)...
AxlTestNet.efi serve-hazard-driver
