@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting serve-tcp-send-cancel...
AxlTestNet.efi serve-tcp-send-cancel
sleep.efi 1
