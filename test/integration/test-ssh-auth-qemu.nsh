@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait

echo Starting SSH server...
ssh-server-selftest.efi %1 %2 authorized_keys credentials sshloglevel=debug
