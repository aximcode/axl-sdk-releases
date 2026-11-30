@echo -off
# test-service-leak-verdict-qemu.sh's commands, run from the directory holding its images
# (booted: fs0:\, pooled: the lease's share directory).
# The 200 ms check after entry runs in the loop, so it goes to the service's
# own log, not the console: `status -n 1` shows it (its newest line).
svc_verdict.efi start --detach
sleep.efi 0.5
svc_verdict.efi status -n 1
svc_verdict.efi stop
svc_verdict_leak.efi start --detach
sleep.efi 0.5
svc_verdict_leak.efi status -n 1
svc_verdict_leak.efi stop
