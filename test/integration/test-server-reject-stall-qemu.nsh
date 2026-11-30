@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

AxlTestNet.efi serve-reject-stall http
AxlTestNet.efi serve-reject-stall 9p
AxlTestNet.efi serve-reject-stall http-recvfail
AxlTestNet.efi serve-reject-stall 9p-recvfail
AxlTestNet.efi serve-reject-stall https-recvfail
