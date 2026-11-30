@echo -off
load vmedia-fs-driver.efi
echo SHA_BEGIN
vmedia-check.efi sha AXLVM:\blob.bin
echo SHA_END
echo DRV_BEGIN
vmedia-check.efi load AXLVM:\big-drv.efi
echo DRV_END
echo TOOL_BEGIN
AXLVM:\sshd.efi --version
echo TOOL_END
echo RE_BEGIN
vmedia-check.efi readerr AXLVM:\ioerr-blob.bin
echo RE_END
echo FR_BEGIN
vmedia-check.efi fread AXLVM:\ioerr-blob.bin
echo FR_END
echo RF_BEGIN
vmedia-check.efi refuse AXLVM:\ioerr-drv.efi
echo RF_END
echo VM_DONE
