@echo -off
# test-mem-verdict-quiet-qemu.sh's commands, run from the directory holding its images
# (booted: fs0:\, pooled: the lease's share directory).
echo VQ-CLEAN-BEGIN
verdict-quiet.efi
echo VQ-CLEAN-END rc=%lasterror%
echo VQ-LEAK-BEGIN
verdict-quiet.efi leak
echo VQ-LEAK-END
echo VQ-LOUD-BEGIN
verdict-quiet.efi loud
echo VQ-LOUD-END
