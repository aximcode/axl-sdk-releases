@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Loading HTTP server driver...
load http-server-driver.efi
sleep.efi 1

echo Driver loaded; firmware timer is now driving the loop.
echo READY
