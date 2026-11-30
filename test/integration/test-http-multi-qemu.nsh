@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1
echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait
ifconfig -l
sleep.efi 1
echo Starting multi-server (TLS 8443 + plain 8081, shared loop)...
AxlTestNet.efi serve-multi-tls
