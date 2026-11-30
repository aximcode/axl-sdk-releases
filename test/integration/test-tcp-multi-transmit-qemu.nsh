@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Running concurrent-Transmit spike...
AxlTestNet.efi tcp-multi-tx 10.0.2.2 %1 %2 %3 %4
