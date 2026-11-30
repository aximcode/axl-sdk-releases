@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting serve-rebind-churn (%1)...
AxlTestNet.efi serve-rebind-churn %1
sleep.efi 1
