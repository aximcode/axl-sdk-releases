@echo -off
echo Connecting drivers...
connect -r
sleep.efi 1

echo Configuring network via DHCP...
ifconfig -s eth0 dhcp

echo === TEST-NETINFO-WAIT ===
netinfo.efi wait --timeout 15
echo WAIT-RC=%lasterror%

echo === TEST-NETINFO-WAIT-NONIC ===
netinfo.efi wait --nic 9 --timeout 1
echo NONIC-RC=%lasterror%

echo === TEST-NETINFO-WAIT-NIC0 ===
netinfo.efi wait --nic 0 --timeout 15
echo NIC0-RC=%lasterror%

echo === TEST-NETINFO-LIST ===
netinfo.efi list

echo === TEST-NETINFO-NO-LOAD ===
netinfo.efi -v --no-load list

echo === TEST-NETINFO-VERBOSE ===
netinfo.efi -v list

echo === TEST-NETINFO-LIST-BUNDLE ===
netinfo.efi list-bundle

echo === TEST-NETINFO-DIAG ===
netinfo.efi diag

echo === TEST-FETCH-GET ===
fetch.efi http://10.0.2.2:%1/hello

echo === TEST-FETCH-404 ===
fetch.efi http://10.0.2.2:%1/no-such-thing

echo === TEST-FETCH-REDIRECT ===
fetch.efi http://10.0.2.2:%1/redirect

echo === TEST-FETCH-SAVE ===
fetch.efi http://10.0.2.2:%1/hello -o fetched.txt
type fetched.txt

echo === TEST-END ===
