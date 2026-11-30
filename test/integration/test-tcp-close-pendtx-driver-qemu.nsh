@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting HTTPS+WS pending-TX close server (resident driver-tick loop)...
AxlTestNet.efi serve-tls-ws-close-pendtx-driver
