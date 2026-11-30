@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Running raised-TPL TCP connect test...
AxlTestNet.efi tcp-connect-rtpl 10.0.2.2 %1
