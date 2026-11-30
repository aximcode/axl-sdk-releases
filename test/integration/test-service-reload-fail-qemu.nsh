@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Loading gen-0 service...
load reload-svc-dxe.efi
sleep.efi 3

echo Reloading it to the poisoned image from this Shell command...
reload-svc.efi
sleep.efi 5
