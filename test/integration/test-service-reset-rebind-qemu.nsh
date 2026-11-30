@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

svc_reset_rebind.efi start --detach
sleep.efi 25
svc_reset_rebind.efi stop
