@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Running echo-client test...
echo-client.efi 10.0.2.2 %1 "hello from UEFI"
